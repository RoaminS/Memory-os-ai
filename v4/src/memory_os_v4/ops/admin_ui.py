"""``memory-os-admin ui`` (4.4.0, Lot 3, chantier 2; D7, D8, D24; arbitrages A16, A20, A30): the local dashboard (the
MCP App ``ui://memory-os/dashboard.html``) in a browser, on ``127.0.0.1`` only, for ONE browser tab.

The process is a small MCP App HOST in front of the shared service:

- upstream, it is the existing HTTP relay (``relay.owner``, ``Relay``, ``SessionToolCatalog``, ``DurableRelay`` with
  the journal label ``admin-ui``): the bearer token is read by the relay's owner task, in this process, and never
  reaches the browser, a log, standard output or a command line; mutations get the relay's journal, its ``l3-v2``
  preflight and its no-replay rule, and the server's ``secret_guard`` applies as for any client;
- downstream, a raw ASGI application served by ``uvicorn`` (already in the lexical closure and qualified with the
  service: no new dependency) on a socket bound to ``127.0.0.1`` by this module (no host or port option): GET routes
  serve the two packaged pages as their pinned bytes (``mcp_app.ui_bytes``), static and public; every state change is
  a POST, authenticated by a session cookie (``HttpOnly``, ``SameSite=Strict``, ``Path=/``) AND a tab key
  (``X-MOS-UI-Key``, kept in the tab's ``sessionStorage``: cookies are not isolated by port on 127.0.0.1), both obtained
  once by spending a one-time link (``secrets.token_urlsafe(32)``, 120 s), with an exact Host and Origin on every
  request;
- what the page may call is exactly ``mcp_app.APP_TOOLS`` (D8/D24): reads, ``memory_task_update`` restricted to the
  patch keys ``mcp_app.APP_PATCH_KEYS`` (A30) and ``memory_forget`` of one ``item_id`` by compare-and-set
  (``expected_revision``, ``request_id``, never a query); ``resources/read`` of the dashboard is served from the local
  pinned bytes (no upstream read, A16).

Compatibility is checked before anything is bound or printed (fail-closed, ``{ok: false, code, error}``): the
upstream must be ``memory-os-v4`` of exactly this version and offer every ``mcp_app.APP_TOOLS`` in its UNFILTERED
catalog.

Limits (not configurable): link 120 s, session idle 30 min, session age 8 h. The one-time link is printed on standard
output only and never put on a command line of this process; a browser is opened only on macOS (the URL on
osascript's standard input) and Windows (``os.startfile``: the shell then starts the default browser with the link on
the browser's command line, readable by the same user, administrators and process-creation audit logs; the link is
spent at first use and expires in 120 s), never elsewhere (``BROWSER`` or ``xdg-open`` would put it on a command line
readable by other local users).

4.4.0 (Lot 5, arbitrages P3, P6): the upstream is wired by ``relay.start_upstream`` (the stdio relay's own wiring: one
``UpstreamState``, the bounded reconnection, the store probe before every request, fail-closed at start), awaited at
most the bound of its first sequence; the six ``MEMORY_V4_RELAY_*`` timing variables are validated first, like the
relay (``relay_settings_invalid``, the names only, nothing contacted, exit 2).

4.5.0: the ``Gateway`` and its ``CLIENT_INFO`` are the one identity point of this host; no notion of user in 4.4.0.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from functools import partial

import anyio
import mcp.types as types

from .. import __version__, _winfs, http_security, mcp_app
from .diagnostics import exception_label
from .durable_relay import MUTATIONS, READS, PreflightRefusal, _relay_error
from .quickstart import _json_nesting_exceeds
# ``OWNER_CLOSE_S``: the relay's own bound for its owner task to leave a connection (one constant, never redefined).
from .relay import (OWNER_CLOSE_S, SessionToolCatalog, configure_from_env, error_code, mutation_client_arguments,
                    owner, start_upstream)
from .settings import RelayTimingError, relay_timing_refusal

logger = logging.getLogger("memory_os_v4.ops.admin_ui")

# ----------------------------------------------------------------------------------------------------- constants
LOOPBACK = "127.0.0.1"
SERVICE_NAME = "memory-os-v4"
NONCE_TTL_S = 120                    # the one-time link, from its display
IDLE_S = 30 * 60                     # a session without any authenticated request
MAX_AGE_S = 8 * 60 * 60              # a session, whatever its activity
OPEN_TIMEOUT_S = 10                  # the browser opener
MAX_BODY = 1024 * 1024               # a POST body
MAX_ARGS = 256 * 1024                # the JSON of the arguments of one tool call
MAX_DEPTH = 64                       # the nesting of those arguments
MAX_BODY_DEPTH = 800                 # the nesting of a whole body, checked before json.loads (4.4.1, D2a)
BACKLOG = 16
JOURNAL_LABEL = "admin-ui"           # <ops_dir>/relay/admin-ui-<uuid>.jsonl, read by memory_request_status and doctor
CLIENT_INFO = types.Implementation(name="memory-os-admin-ui", version=__version__)
OSASCRIPT = "/usr/bin/osascript"

# The tools the page may never reach (D8, A4): free writes of facts or blocks, ingestion, maintenance, task creation,
# the status tools. Disjoint from ``mcp_app.APP_TOOLS`` (checked at start).
FORBIDDEN_FOR_UI = frozenset({
    "memory_chat_save", "memory_add_facts", "memory_block_set", "memory_block_compare_and_set", "memory_ingest",
    "memory_migrate_v3", "memory_consolidate", "memory_compact", "memory_task_create", "memory_status",
    "memory_request_status"})
# The arguments each app mutation may carry through this host (A5, A30; ``client_provenance`` is overwritten).
MUTATION_KEYS = {
    "memory_forget": frozenset({"project", "item_id", "expected_revision", "request_id", "reason",
                                "client_provenance"}),
    "memory_task_update": frozenset({"project", "task_id", "expected_etag", "request_id", "reason", "patch",
                                     "evidence", "client_provenance"}),
}
REVISION = re.compile(r"[0-9a-f]{64}")
RPC_METHODS = ("tools/call", "resources/read")
ENVELOPE_KEYS = frozenset({"jsonrpc", "id", "method", "params"})
UPSTREAM_ERROR = -32000

# --------------------------------------------------------------------------------------------- HTTP: the surface
LINK_PATH = re.compile(rb"/s/[A-Za-z0-9_-]{43}")
LINK_URL = re.compile(r"http://127\.0\.0\.1:[0-9]{1,5}/s/[A-Za-z0-9_-]{43}")
STATIC_ROUTES = {b"/": "host", b"/app/dashboard.html": "app", b"/rpc": "rpc", b"/bye": "bye"}
ROUTE_METHODS = {"host": ("GET",), "app": ("GET",), "link": ("GET", "POST"), "rpc": ("POST",), "bye": ("POST",)}
# Headers whose duplicates would make a security decision ambiguous.
SINGLE_HEADERS = (b"host", b"origin", b"cookie", b"x-mos-ui-key", b"content-type", b"content-length",
                  b"sec-fetch-site", b"transfer-encoding")
# At most this many values of the session cookie's name are compared (see ``_cookies``).
MAX_COOKIE_VALUES = 8
GET_SITES = (b"none", b"same-origin")
POST_SITES = (b"same-origin",)
COMMON_HEADERS = ((b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff"),
                  (b"referrer-policy", b"no-referrer"), (b"cross-origin-resource-policy", b"same-origin"))
JSON_CSP = b"default-src 'none'; frame-ancestors 'none'; sandbox"
HOST_CSP_EXTRA = "; frame-ancestors 'none'"
DASHBOARD_CSP_EXTRA = "; frame-ancestors 'self'; sandbox allow-scripts"
_META_CSP = re.compile(rb'<meta http-equiv="Content-Security-Policy" content="([^"<>\r\n]{1,4096})">')

# ------------------------------------------------------------------------------------------------- fixed texts
RESOURCE_INVALID = "the packaged dashboard pages are missing or altered; reinstall memory-os-ai (nothing was started)."
REFUSALS = {
    "params_invalid": "Invalid params",
    "tool_not_allowed": "This tool is not available to the dashboard",
    "arguments_invalid": "Invalid arguments",
    "arguments_too_large": "Arguments too large",
    "request_id_required": "A change needs its own request_id (1-200 characters)",
    "query_refused": "A change by query is not available to the dashboard",
    "argument_not_allowed": "An argument is not available to the dashboard for this change",
    "item_id_required": "A soft-delete needs the item_id",
    "expected_revision_required": "A soft-delete needs the item's revision as last read (expected_revision)",
    "patch_invalid": "A task change needs a patch",
    "patch_key_refused": "This field of a task is not changed from the dashboard",
    "resource_not_allowed": "Resource not available",
}
MUTATION_FAILED = ("memory-os-admin ui: the outcome of this change is unknown; it is never retried automatically. Read "
                   "its status (memory_request_status with its request_id, or memory-os-admin doctor) first.")
READ_FAILED = "memory-os-admin ui: {code}: the read was not answered; nothing was changed and reading again is safe."


class UiRefused(Exception):
    """Refusal before service: ``code`` (stable) and a fixed English ``message``, never a received value or secret."""

    def __init__(self, code: str, message: str):
        super().__init__(code)
        self.code, self.message = code, message


class RpcRefusal(Exception):
    """A tool call or read refused by this host's allow-list: -32602, ``data.code``; the upstream is never called."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class RpcFailure(Exception):
    """An upstream call that did not answer: a JSON-RPC error with a fixed message and a ``data`` dict."""

    def __init__(self, code: int, message: str, data: dict):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


# ------------------------------------------------------------------------------------------- contract and upstream
def check_contract() -> None:
    """The dashboard contract (``mcp_app``) agrees with the relay: app mutations are journaled mutations, app reads
    are replayable reads, no app tool is forbidden, every app mutation has its argument list here."""
    reads = mcp_app.APP_TOOLS - mcp_app.APP_MUTATIONS
    if (not mcp_app.APP_MUTATIONS <= MUTATIONS or not mcp_app.APP_MUTATIONS <= mcp_app.APP_TOOLS
            or not reads <= READS or reads & MUTATIONS or mcp_app.APP_TOOLS & FORBIDDEN_FOR_UI
            or set(MUTATION_KEYS) != set(mcp_app.APP_MUTATIONS)):
        raise UiRefused("ui_contract_inconsistent",
                        "internal: the dashboard contract and the relay disagree; nothing was started.")


def _shown(version) -> str:
    """A version as printed in a refusal: only a short plain value (the upstream's text is never echoed)."""
    return version if isinstance(version, str) and re.fullmatch(r"[0-9A-Za-z.+-]{1,32}", version) else "unknown"


def check_identity(init: types.InitializeResult) -> None:
    info = init.serverInfo
    if info.name != SERVICE_NAME:
        raise UiRefused("upstream_not_memory_os",
                        "the service at MEMORY_V4_URL is not memory-os-v4; nothing was started.")
    if info.version != __version__:
        raise UiRefused("upstream_version_mismatch",
                        f"the service is memory-os-v4 {_shown(info.version)} and this command {__version__}: the "
                        "dashboard needs the same version on both sides (upgrade or restart the service).")


def check_catalog(init: types.InitializeResult, names) -> None:
    """``mcp_app.APP_TOOLS`` within the UNFILTERED catalog of the session (``SessionToolCatalog.names``)."""
    if not mcp_app.APP_TOOLS <= set(names):
        raise UiRefused("upstream_without_ui",
                        f"the service memory-os-v4 {_shown(init.serverInfo.version)} does not offer the dashboard "
                        f"tools that memory-os-admin ui {__version__} needs; nothing was started.")


def upstream_refusal(code: str) -> UiRefused:
    return UiRefused(code, f"the memory service could not be used ({code}); nothing was sent. Start the service and "
                           "check MEMORY_V4_URL and MEMORY_V4_TOKEN_FILE.")


# ------------------------------------------------------------------------------------------------------ the pages
def page_csp(html: bytes) -> str:
    """The Content-Security-Policy of a pinned page (its one ``<meta http-equiv>``), repeated as a header with the
    directives a meta policy cannot carry. Fail-closed on anything unexpected."""
    found = _META_CSP.findall(html)
    try:
        policy = found[0].decode("ascii") if len(found) == 1 else ""
    except UnicodeDecodeError:
        policy = ""
    names = [directive.strip().split(" ", 1)[0] for directive in policy.split(";")]
    if (not policy or names.count("default-src") != 1 or names.count("script-src") != 1 or "unsafe" in policy
            or "frame-ancestors" in names or "sandbox" in names):
        raise UiRefused("ui_resource_invalid", RESOURCE_INVALID)
    return policy


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: tuple = ()

    async def __call__(self, send) -> None:
        headers = [*COMMON_HEADERS, (b"content-length", str(len(self.body)).encode("ascii")), *self.headers]
        await send({"type": "http.response.start", "status": self.status, "headers": headers})
        await send({"type": "http.response.body", "body": self.body})


def json_response(status: int, payload, *headers) -> Response:
    body = json.dumps(payload, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")
    return Response(status, body, ((b"content-type", b"application/json"), (b"content-security-policy", JSON_CSP),
                                   (b"x-frame-options", b"DENY"), *headers))


def error_response(status: int, code: str) -> Response:
    return json_response(status, {"error": code})


@dataclass(frozen=True)
class Pages:
    """The two packaged pages, verified once (``mcp_app.ui_bytes``: size, sha256 of ``UI_FILES``, UTF-8)."""
    host: bytes
    dashboard: bytes
    host_csp: str
    dashboard_csp: str

    @classmethod
    def load(cls) -> "Pages":
        try:
            host = mcp_app.ui_bytes(mcp_app.ADMIN_HOST_FILE)
            dashboard = mcp_app.ui_bytes(mcp_app.DASHBOARD_FILE)
        except mcp_app.DashboardUnavailable:
            raise UiRefused("ui_resource_invalid", RESOURCE_INVALID) from None
        return cls(host, dashboard, page_csp(host) + HOST_CSP_EXTRA, page_csp(dashboard) + DASHBOARD_CSP_EXTRA)

    def host_page(self) -> Response:
        return Response(200, self.host, ((b"content-type", b"text/html; charset=utf-8"),
                                         (b"content-security-policy", self.host_csp.encode("ascii")),
                                         (b"x-frame-options", b"DENY"),
                                         (b"cross-origin-opener-policy", b"same-origin")))

    def dashboard_page(self) -> Response:
        return Response(200, self.dashboard, ((b"content-type", b"text/html; charset=utf-8"),
                                              (b"content-security-policy", self.dashboard_csp.encode("ascii")),
                                              (b"x-frame-options", b"SAMEORIGIN")))

    def resource(self) -> dict:
        """``resources/read`` of the dashboard, from the local pinned bytes (A16), as the server answers it."""
        content = types.TextResourceContents(uri=mcp_app.DASHBOARD_URI, mimeType=mcp_app.UI_MIME,
                                             text=self.dashboard.decode("utf-8"))
        return types.ReadResourceResult(contents=[content]).model_dump(mode="json", by_alias=True, exclude_none=True)


# ------------------------------------------------------------------------------------- the link and the session
def _digest(value) -> bytes:
    raw = value if isinstance(value, bytes) else str(value).encode("utf-8", "surrogateescape")
    return hashlib.sha256(raw).digest()


@dataclass
class Session:
    cookie_digest: bytes
    key_digest: bytes
    created: float
    last_seen: float


class UiState:
    """The one-time link and the ONE session of this process. Only sha256 digests of the link, the cookie and the
    tab key are kept. Synchronous methods: each check-and-change is atomic in the event loop."""

    def __init__(self, port: int, nonce: str, *, project: str | None = None, clock=time.monotonic, say=None):
        self.port = port
        self.authority = f"{LOOPBACK}:{port}".encode("ascii")
        self.origin = f"http://{LOOPBACK}:{port}".encode("ascii")
        self.cookie_name = f"mos_ui_{port}"
        self.open_arguments = {} if project is None else {"project": project}
        self._nonce = _digest(nonce)
        self._clock = clock
        self._say = say or (lambda line: None)
        self.link_state = "pending"           # pending -> open -> spent | expired
        self.link_deadline = None
        self.session: Session | None = None
        self.stop_reason: str | None = None
        self.exit_code: int | None = None
        self._reuse_reported = False

    def arm(self) -> None:
        """The link is printed: it may be spent within :data:`NONCE_TTL_S` from now."""
        if self.link_state == "pending":
            self.link_state, self.link_deadline = "open", self._clock() + NONCE_TTL_S

    def nonce_matches(self, nonce: str) -> bool:
        return hmac.compare_digest(_digest(nonce), self._nonce)

    def exchange(self, nonce: str):
        """Spend the link, once: (``"ok"``, (cookie, tab key)); (``"spent"``, None) for any later use (reported once
        on standard output, without the link); (None, None) for another value (nothing changes)."""
        if not self.nonce_matches(nonce):
            return None, None
        self.due()
        if self.link_state != "open" or self.session is not None or self.stop_reason is not None:
            if self.link_state == "spent" and not self._reuse_reported:
                self._reuse_reported = True
                self._say("refused another use of the one-time link. If it was not you, stop now (Ctrl+C).")
            return "spent", None
        now = self._clock()
        cookie, key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.link_state = "spent"
        self.session = Session(_digest(cookie), _digest(key), now, now)
        self._say(f"browser session opened (link spent; idle limit {IDLE_S // 60} min).")
        return "ok", (cookie, key)

    def authenticate(self, cookies, key) -> bool:
        """The cookie AND the tab key of the live session; refreshes its activity. ``cookies``: the values of the
        session cookie's name (:func:`_cookies`); one of them must be the session's (each one is compared)."""
        if self.due() or self.session is None or not cookies or key is None:
            return False
        good_cookie = False
        for cookie in cookies:
            good_cookie = hmac.compare_digest(_digest(cookie), self.session.cookie_digest) or good_cookie
        good_key = hmac.compare_digest(_digest(key), self.session.key_digest)
        if not (good_cookie and good_key):
            return False
        self.session.last_seen = self._clock()
        return True

    def due(self) -> bool:
        """The expiries (link without session, idle, age): True once stopped. Called by the server's loop and before
        every use of the link or the session."""
        if self.stop_reason is None:
            now = self._clock()
            if self.session is None:
                if self.link_state == "open" and now > self.link_deadline:
                    self.link_state = "expired"
                    self.stop("link_expired", 1)
            elif now - self.session.last_seen > IDLE_S:
                self.stop("idle", 0)
            elif now - self.session.created > MAX_AGE_S:
                self.stop("max_age", 0)
        return self.stop_reason is not None

    def stop(self, reason: str, code: int) -> None:
        if self.stop_reason is None:
            self.stop_reason, self.exit_code = reason, code
        self.session = None


# --------------------------------------------------------------------------------------------- the allow-list
def _too_deep(value, limit: int = MAX_DEPTH) -> bool:
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(item, dict):
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)
    return False


def check_tool_call(name, arguments) -> dict:
    """The tool calls this host lets through (D8, D24, A5, A30): ``mcp_app.APP_TOOLS`` exactly; for the two app
    mutations, a ``request_id`` given by the page (never generated here), never a query, only their listed
    arguments, ``memory_forget`` of one ``item_id`` with its ``expected_revision``, ``memory_task_update`` with patch
    keys within ``mcp_app.APP_PATCH_KEYS``. Raises :class:`RpcRefusal`; returns a copy of the arguments."""
    if not isinstance(name, str) or name not in mcp_app.APP_TOOLS:
        raise RpcRefusal("tool_not_allowed")
    arguments = {} if arguments is None else arguments
    if not isinstance(arguments, dict) or _too_deep(arguments):
        raise RpcRefusal("arguments_invalid")
    if len(json.dumps(arguments, ensure_ascii=False).encode("utf-8")) > MAX_ARGS:
        raise RpcRefusal("arguments_too_large")
    if name in mcp_app.APP_MUTATIONS:
        if "query" in arguments:
            raise RpcRefusal("query_refused")
        request_id = arguments.get("request_id")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 200:
            raise RpcRefusal("request_id_required")
        if not set(arguments) <= MUTATION_KEYS[name]:
            raise RpcRefusal("argument_not_allowed")
        if name == "memory_forget":
            if not isinstance(arguments.get("item_id"), str) or not arguments["item_id"]:
                raise RpcRefusal("item_id_required")
            revision = arguments.get("expected_revision")
            if not isinstance(revision, str) or not REVISION.fullmatch(revision):
                raise RpcRefusal("expected_revision_required")
        else:
            patch = arguments.get("patch")
            if not isinstance(patch, dict) or not patch:
                raise RpcRefusal("patch_invalid")
            if not set(patch) <= mcp_app.APP_PATCH_KEYS:
                raise RpcRefusal("patch_key_refused")
    return dict(arguments)


class Gateway:
    """The only way to the service: ``DurableRelay.call`` (journal, preflight, no mutation replay), the mutation
    provenance of :data:`CLIENT_INFO` (``relay.mutation_client_arguments``: a value from the page is overwritten)."""

    def __init__(self, relay, durable, catalog):
        self.relay, self.durable, self.catalog = relay, durable, catalog

    async def call_tool(self, name: str, arguments: dict) -> dict:
        mutation = name in mcp_app.APP_MUTATIONS
        if mutation:
            arguments = mutation_client_arguments(name, arguments, CLIENT_INFO, self.catalog)
        try:
            result = await self.durable.call(name, arguments)
        except PreflightRefusal as exc:          # nothing sent (secret_guard included: not_sent, mutation_sent false)
            result = types.CallToolResult(isError=True, structuredContent=exc.details,
                                          content=[types.TextContent(type="text", text=str(exc))])
        except Exception as exc:  # noqa: BLE001 - reduced to a stable code; its text never reaches the page
            raise self.failure(exc, mutation, arguments) from None
        return result.model_dump(mode="json", by_alias=True, exclude_none=True)

    def failure(self, exc: BaseException, mutation: bool, arguments: dict) -> RpcFailure:
        # 4.4.0 (Lot 5): the relay's error of THIS call (``relay_error`` on the exception) before ``last_error``,
        # which the concurrent requests of the page share.
        code = (_relay_error(exc) or getattr(self.relay, "last_error", None) or {}).get("code") or "relay_error"
        if mutation:
            # The relay's own refusal names its code ("memory-os: request_id=...; code=<code>; ..."): kept as a code.
            found = re.match(r"memory-os: request_id=[^;]{1,200}; code=([a-z_]{1,64});", str(exc))
            return RpcFailure(UPSTREAM_ERROR, MUTATION_FAILED, {
                "code": found.group(1) if found else code, "uncertain": True, "automatic_retry": False,
                "request_id": arguments.get("request_id")})
        return RpcFailure(UPSTREAM_ERROR, READ_FAILED.format(code=code),
                          {"code": code, "uncertain": False, "automatic_retry": False})


# ---------------------------------------------------------------------------------------- the ASGI application
def _strict_json(raw: bytes):
    """JSON without duplicate keys, NaN or infinities, nested at most :data:`MAX_BODY_DEPTH` deep (ValueError
    otherwise). 4.4.1 (D2a): the bound is explicit, never a RecursionError: CPython 3.12 and 3.13 parse 5 000 levels
    that 3.11 refuses, so the same body had two error codes. The bound is just under what 3.11 parses here (about 940
    levels, less its call stack), so that arguments too deep keep their own code up to it. The brackets are counted
    first: the walk outside the strings runs only when there are enough of them to go beyond the bound."""
    def pairs(items):
        keys = [key for key, _ in items]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate key")
        return dict(items)

    def constant(name):
        raise ValueError("non-finite number")

    try:
        text = raw.decode("utf-8")
        if text.count("[") + text.count("{") > MAX_BODY_DEPTH and _json_nesting_exceeds(text, MAX_BODY_DEPTH):
            raise ValueError("JSON nested too deeply")
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except (UnicodeDecodeError, RecursionError):
        raise ValueError("invalid JSON") from None


def _empty_object(raw: bytes) -> bool:
    try:
        return _strict_json(raw) == {}
    except ValueError:
        return False


def _cookies(raw: bytes | None, name: str) -> tuple:
    """The non-empty values of the cookie ``name`` in the Cookie header (other cookies are ignored); () when there is
    none, the header is not ASCII or it holds more than :data:`MAX_COOKIE_VALUES` of them. Cookies are not isolated by
    port: a page of another port of 127.0.0.1 can set the same name (with a narrower Path, sent first); requiring ONE
    value would let it lock the session out. The session accepts the value that is its own; the tab key, which no
    other port can read, remains the barrier."""
    if raw is None:
        return ()
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return ()
    values = tuple(value for value in (part.split("=", 1)[1].strip() for part in text.split(";")
                                       if "=" in part and part.split("=", 1)[0].strip() == name) if value)
    return values if len(values) <= MAX_COOKIE_VALUES else ()


def _route(raw_path):
    if not isinstance(raw_path, (bytes, bytearray)):
        return None
    raw_path = bytes(raw_path)
    if raw_path in STATIC_ROUTES:
        return STATIC_ROUTES[raw_path]
    return "link" if LINK_PATH.fullmatch(raw_path) else None


def _envelope_ok(message) -> bool:
    if not isinstance(message, dict) or not set(message) <= ENVELOPE_KEYS or message.get("jsonrpc") != "2.0":
        return False
    ident = message.get("id")
    return ("id" in message and isinstance(message.get("method"), str)
            and ((isinstance(ident, int) and not isinstance(ident, bool) and abs(ident) < 2 ** 53)
                 or (isinstance(ident, str) and 1 <= len(ident) <= 64)))


def _rpc_result(ident, result) -> Response:
    return json_response(200, {"jsonrpc": "2.0", "id": ident, "result": result})


def _rpc_error(ident, code: int, message: str, data) -> Response:
    data = {"code": data} if isinstance(data, str) else data
    return json_response(200, {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message,
                                                                          "data": data}})


async def _read_body(receive, limit: int):
    """The request body, at most ``limit`` bytes; None on a disconnection or a larger body."""
    chunks, size = [], 0
    while True:
        message = await receive()
        if message.get("type") != "http.request":
            return None
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


class AdminUiApp:
    """The ASGI application. Fixed order, cheapest first, no body read before authentication: duplicated security
    headers (400), Host exactly ``127.0.0.1:<port>`` (421), Origin exact when present and required on POST (403),
    ``Sec-Fetch-Site`` (403), no query (400), exact raw path (404), method (405); then for a POST: JSON content type
    (415), declared length (411, 413), the link or the session (404/401), the body. Every answer carries
    ``Cache-Control: no-store``, ``nosniff``, ``no-referrer``, ``same-origin`` resources, no CORS header."""

    def __init__(self, state: UiState, pages: Pages, gateway):
        self.state, self.pages, self.gateway = state, pages, gateway

    async def __call__(self, scope, receive, send) -> None:
        kind = scope.get("type")
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if kind != "http":
            return
        try:
            response = await self.respond(scope, receive)
        except Exception as exc:  # noqa: BLE001 - fail closed; only the listed class name is ever logged
            logger.error("memory-os-admin ui: request failed (%s)", exception_label(exc))
            response = error_response(500, "internal_error")
        await response(send)

    async def respond(self, scope, receive) -> Response:
        state = self.state
        headers = [(bytes(name).lower(), bytes(value)) for name, value in scope.get("headers") or ()]
        counts = Counter(name for name, _ in headers)
        if any(counts[name] > 1 for name in SINGLE_HEADERS):
            return error_response(400, "ambiguous_headers")
        values = dict(headers)
        if values.get(b"host") != state.authority:
            return error_response(421, "host_refused")
        method = scope.get("method")
        origin = values.get(b"origin")
        if (origin is not None or method == "POST") and origin != state.origin:
            return error_response(403, "origin_refused")
        site = values.get(b"sec-fetch-site")
        if site is not None and site not in (POST_SITES if method == "POST" else GET_SITES):
            return error_response(403, "fetch_site_refused")
        if scope.get("query_string"):
            return error_response(400, "query_refused")
        route = _route(scope.get("raw_path"))
        if route is None:
            return error_response(404, "not_found")
        if method not in ROUTE_METHODS[route]:
            return error_response(405, "method_not_allowed")
        if method == "GET":
            return self.pages.dashboard_page() if route == "app" else self.pages.host_page()
        if values.get(b"content-type", b"").split(b";", 1)[0].strip().lower() != b"application/json":
            return error_response(415, "content_type_refused")
        length = values.get(b"content-length")
        if length is None:
            return error_response(411, "length_required")
        if not length.isdigit() or len(length) > 9 or int(length) > MAX_BODY:
            return error_response(413, "body_too_large")
        if route == "link":
            nonce = bytes(scope["raw_path"])[3:].decode("ascii")
            if not state.nonce_matches(nonce):
                return error_response(404, "not_found")
        elif not state.authenticate(_cookies(values.get(b"cookie"), state.cookie_name), values.get(b"x-mos-ui-key")):
            return error_response(401, "session_required")
        body = await _read_body(receive, MAX_BODY)
        if body is None:
            return error_response(400, "body_incomplete")
        if route == "link":
            return self.exchange(nonce, body)
        if route == "bye":
            return self.bye(body)
        return await self.rpc(body)

    def exchange(self, nonce: str, body: bytes) -> Response:
        if not _empty_object(body):
            return error_response(400, "body_invalid")
        outcome, values = self.state.exchange(nonce)
        if outcome is None:
            return error_response(404, "not_found")
        if outcome != "ok":
            return error_response(410, "link_spent")
        cookie, key = values
        set_cookie = f"{self.state.cookie_name}={cookie}; HttpOnly; Path=/; SameSite=Strict".encode("ascii")
        return json_response(200, {"ok": True, "key": key, "open_arguments": dict(self.state.open_arguments),
                                   "idle_s": IDLE_S}, (b"set-cookie", set_cookie))

    def bye(self, body: bytes) -> Response:
        if not _empty_object(body):
            return error_response(400, "body_invalid")
        self.state.stop("closed_by_browser", 0)
        cleared = f"{self.state.cookie_name}=; Max-Age=0; HttpOnly; Path=/; SameSite=Strict".encode("ascii")
        return json_response(200, {"ok": True}, (b"set-cookie", cleared))

    async def rpc(self, body: bytes) -> Response:
        try:
            message = _strict_json(body)
        except ValueError:
            return _rpc_error(None, types.PARSE_ERROR, "Parse error", "json_invalid")
        if not _envelope_ok(message):
            return _rpc_error(None, types.INVALID_REQUEST, "Invalid request", "envelope_invalid")
        ident, method, params = message["id"], message["method"], message.get("params")
        if method not in RPC_METHODS:
            return _rpc_error(ident, types.METHOD_NOT_FOUND, "Method not found", "method_not_allowed")
        try:
            if not isinstance(params, dict):
                raise RpcRefusal("params_invalid")
            if method == "resources/read":
                if not set(params) <= {"uri"}:
                    raise RpcRefusal("params_invalid")
                if params.get("uri") != mcp_app.DASHBOARD_URI:
                    raise RpcRefusal("resource_not_allowed")
                return _rpc_result(ident, self.pages.resource())
            if not set(params) <= {"name", "arguments"}:
                raise RpcRefusal("params_invalid")
            name = params.get("name")
            arguments = check_tool_call(name, params.get("arguments"))
            return _rpc_result(ident, await self.gateway.call_tool(name, arguments))
        except RpcRefusal as exc:
            return _rpc_error(ident, types.INVALID_PARAMS, REFUSALS[exc.code], exc.code)
        except RpcFailure as exc:
            return _rpc_error(ident, exc.code, exc.message, exc.data)


# ---------------------------------------------------------------------------------------- listener and browser
def bind_loopback() -> socket.socket:
    """A listening TCP socket on ``127.0.0.1`` and an ephemeral port: no reuse option (POSIX), exclusive (Windows),
    not inheritable. There is no other address and no option for one."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if _winfs.WINDOWS:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((LOOPBACK, 0))
        sock.listen(BACKLOG)
        sock.set_inheritable(False)
        if sock.getsockname()[0] != LOOPBACK:
            raise UiRefused("bind_not_loopback", "the dashboard listener is not on 127.0.0.1; nothing was started.")
    except OSError:
        sock.close()
        raise UiRefused("bind_failed", "no loopback port could be bound for the dashboard; nothing was started.") \
            from None
    except UiRefused:
        sock.close()
        raise
    return sock


def open_policy(no_open: bool, platform: str, environ) -> tuple:
    """(``"osascript"`` | ``"windows"`` | None, the line that says so). This process never puts the one-time link on
    a command line: macOS gives it to osascript on its standard input; Windows to ``os.startfile`` (ShellExecute),
    after which the shell starts the default browser with the link on the browser's command line (readable by the same
    user, administrators and process-creation audit logs; the link is spent at first use, a reuse is refused and
    reported). Elsewhere, and whenever ``BROWSER`` is set (an opener on a command line), nothing is opened."""
    if no_open:
        return None, "Not opened automatically (--no-open): paste the link into ONE browser."
    if environ.get("BROWSER"):
        return None, ("Not opened automatically (BROWSER is set: the link would be on a command line): paste it "
                      "into ONE browser.")
    if platform == "darwin":
        return "osascript", "Opening it in the default browser..."
    if platform == "win32":
        return "windows", "Opening it in the default browser..."
    return None, ("Not opened automatically on this system (the link would be visible to other local users in the "
                  "process list): paste it into ONE browser.")


def open_url(kind: str, url: str, *, run=None, startfile=None) -> bool:
    if not LINK_URL.fullmatch(url):
        return False
    if kind == "osascript":
        run = subprocess.run if run is None else run
        result = run([OSASCRIPT], input=f'open location "{url}"'.encode("ascii"), stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, timeout=OPEN_TIMEOUT_S, check=False)
        return result.returncode == 0
    if kind == "windows":
        (os.startfile if startfile is None else startfile)(url)  # noqa: S606 - Windows only; see open_policy
        return True
    return False


async def _open_browser(kind: str, url: str, say) -> None:
    opened = False
    try:
        with anyio.fail_after(OPEN_TIMEOUT_S + 1):
            opened = await anyio.to_thread.run_sync(partial(open_url, kind, url), abandon_on_cancel=True)
    except Exception:  # noqa: BLE001 - timeout or OS error: the link is on standard output
        opened = False
    if not opened:
        say("The browser could not be opened: paste the link above into ONE browser.")


# ------------------------------------------------------------------------------------------------ the process
def _printer(out):
    stream = sys.stdout if out is None else out

    def say(line: str) -> None:
        stream.write(line + "\n")
        stream.flush()
    return say


def _stop_signals() -> tuple:
    import signal
    return (signal.SIGINT, signal.SIGTERM, *((signal.SIGBREAK,) if _winfs.WINDOWS else ()))


def _note_stop_signals(state: UiState):
    """Before serving (main thread only): a stop signal only stops the session. ``uvicorn`` handles the signals while
    it serves and re-raises the one it got after its shutdown: it lands here, for a clean exit 0."""
    import signal
    import threading

    if threading.current_thread() is not threading.main_thread():
        return {}

    def noted(signum, frame):
        state.stop("signal", 0)
    return {signum: signal.signal(signum, noted) for signum in _stop_signals()}


def _restore_signals(previous: dict) -> None:
    import signal
    for signum, handler in previous.items():
        signal.signal(signum, handler)


def _server_class():
    import uvicorn

    class AdminServer(uvicorn.Server):
        """The URL is printed once the socket serves; the loop also ends on the session's expiries and stop."""

        def __init__(self, config, state: UiState, on_started):
            super().__init__(config)
            self.state, self.on_started = state, on_started

        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                self.on_started()

        async def on_tick(self, counter: int) -> bool:
            if self.state.due():
                return True
            return await super().on_tick(counter)

    return AdminServer


async def _serve(sock: socket.socket, pages: Pages, gateway: Gateway, args, policy: tuple, say, clock,
                 service: str) -> int:
    import uvicorn

    port = sock.getsockname()[1]
    nonce = secrets.token_urlsafe(32)
    state = UiState(port, nonce, project=args.project, clock=clock, say=say)
    url = f"http://{LOOPBACK}:{port}/s/{nonce}"
    kind, notice = policy
    config = uvicorn.Config(AdminUiApp(state, pages, gateway), lifespan="off", http="h11", ws="none",
                            log_config=None, log_level="error", access_log=False, proxy_headers=False,
                            server_header=False, date_header=False, limit_concurrency=32, timeout_keep_alive=5,
                            timeout_graceful_shutdown=5, backlog=BACKLOG)
    async with anyio.create_task_group() as group:
        def started() -> None:
            say(f"memory-os-admin ui: service {service} (dashboard verified, sha256 "
                f"{mcp_app.UI_FILES[mcp_app.DASHBOARD_FILE][:12]})")
            say(f"Open this one-time link in ONE browser within {NONCE_TTL_S} s; it is spent at first use, never "
                "share it:")
            say(url)
            say(notice)
            say("Ctrl+C stops the dashboard.")
            state.arm()
            if kind is not None:
                group.start_soon(_open_browser, kind, url, say)

        server = _server_class()(config, state, started)
        previous = _note_stop_signals(state)
        try:
            await server.serve(sockets=[sock])
        finally:
            _restore_signals(previous)
            group.cancel_scope.cancel()
    if state.stop_reason is None:
        state.stop("signal", 0)
    say(f"stopped ({state.stop_reason}).")
    return state.exit_code


async def _session(settings, upstream: tuple, pages: Pages, args, policy, say, clock) -> int:
    """``upstream``: what ``relay.start_upstream`` returned (relay, durable, state, init)."""
    relay, durable, _state, init = upstream
    if isinstance(init, BaseException):
        raise upstream_refusal(error_code(init))
    check_identity(init)
    catalog = SessionToolCatalog()
    await catalog.prefetch(relay)
    check_catalog(init, catalog.names())
    sock = bind_loopback()
    service = f"{SERVICE_NAME} {_shown(init.serverInfo.version)} at {settings.url}"
    return await _serve(sock, pages, Gateway(relay, durable, catalog), args, policy, say, clock, service)


async def run(args, settings, *, out=None, clock=time.monotonic, platform=None, environ=None) -> int:
    """Checks (container, contract, local pages, upstream identity, version and catalog), then the loopback listener
    and the session. Raises :class:`UiRefused` before anything is bound or printed; returns the exit code."""
    say = _printer(out)
    if http_security.in_container():
        raise UiRefused("ui_in_container", "memory-os-admin ui does not run in a container: the browser is outside "
                                           "it and the dashboard never listens beyond 127.0.0.1.")
    check_contract()
    pages = Pages.load()
    policy = open_policy(bool(args.no_open), sys.platform if platform is None else platform,
                         os.environ if environ is None else environ)
    outcome: dict = {}
    async with anyio.create_task_group() as group:
        relay = durable = None
        try:
            # 4.4.0 (Lot 5, P6): the relay's one wiring; ``owner`` as named in this module (the tests replace it).
            upstream = await start_upstream(settings, group, client_label=JOURNAL_LABEL, owner_task=owner)
            relay, durable = upstream[0], upstream[1]
            outcome["value"] = await _session(settings, upstream, pages, args, policy, say, clock)
        except UiRefused as exc:
            outcome["value"] = exc
        finally:
            if durable is not None:
                durable.close()
            if relay is not None:
                await relay.aclose()              # the owner closes its connection in its own task
            group.cancel_scope.deadline = min(group.cancel_scope.deadline, anyio.current_time() + OWNER_CLOSE_S)
    value = outcome.get("value")
    if isinstance(value, UiRefused):
        raise value
    return value


def main(args, settings, *, out=None) -> int:
    """``memory-os-admin ui``: logs on standard error only (``logfile``, third-party messages withheld)."""
    from .. import logfile

    try:  # 4.4.0 (Lot 5, P3): the relay's timing, validated as the relay does, before anything is contacted
        configure_from_env()
    except RelayTimingError as exc:
        raise UiRefused("relay_settings_invalid", f"{relay_timing_refusal(exc.names)}.") from None
    try:
        logfile.configure("stdio")
    except ValueError:
        raise UiRefused("invalid_settings", "MEMORY_V4_LOG_LEVEL is not a logging level name.") from None
    options = {}
    if _winfs.WINDOWS:                                  # 4.5.0: asyncio's own loop would stop listening at the first lost accept
        from ..http_protocol import KeepingLoop
        options["loop_factory"] = KeepingLoop
    try:
        return anyio.run(partial(run, args, settings, out=out), backend_options=options)
    except KeyboardInterrupt:
        raise UiRefused("interrupted", "stopped before the dashboard was served; nothing was started.") from None
