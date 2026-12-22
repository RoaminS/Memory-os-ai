"""4.4.0, Lot 3 (chantier 2, SEP-1865 "MCP Apps"; arbitrages A1-A9, A15, A18, A23, A24, A29-A31): THE contract of the
local dashboard, owned by the server and imported by the relay, ``memory-os-admin ui`` and the tests (no other copy).

Pure: constants and functions, no I/O at import. The packaged HTML (``resources/ui/``) is read on first use only, and
served only if it is exactly the pinned bytes (:data:`UI_FILES`, sha256 constants, no ``.sha256`` file in the package,
A9); anything else raises :class:`DashboardUnavailable` (fail-closed, never served).

The gate (D24, A2, A3), one policy for every transport, applied by the stdio server and by the relay:

- a client that announces the ``io.modelcontextprotocol/ui`` extension in the EXACT form (:func:`client_supports_ui`)
  sees the whole catalog, the UI ``_meta`` of :data:`UI_TOOLS` and the dashboard in ``resources/list``;
- any other client sees the 4.3.1 catalog: :data:`UI_TOOLS` removed as a block, no tool with a UI key in its ``_meta``,
  ``resources/list`` empty (:func:`present_tools`, :func:`present_resources`);
- ``resources/read`` and ``tools/call`` are served to everyone: the capability and ``clientInfo`` are declarative, not
  authenticated, so the gate is a presentation, never a security boundary; what an app may DO is bounded by
  construction (:data:`APP_TOOLS`: reads, tasks by compare-and-set, soft-delete by compare-and-set, D8);
- the stateless streamable HTTP transport never knows the capability (each POST is its own session): it lists the
  whole catalog and DELEGATES the gate to its only supported clients, the relay (which filters for its own downstream
  client) and ``memory-os-admin ui`` (a UI host by construction) (A3, :func:`session_ui`; to be reported to Romain at
  Point B as an interpretation of D24).

4.5.0: an authorization per authenticated principal can be added to ``present_*`` and to the handlers without changing
any schema.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.resources
import logging

from functools import lru_cache

from mcp.types import Resource

logger = logging.getLogger("memory_os_v4.mcp_app")

# ------------------------------------------------------------------------------------------------- identifiers
UI_EXTENSION = "io.modelcontextprotocol/ui"
UI_MIME = "text/html;profile=mcp-app"
DASHBOARD_URI = "ui://memory-os/dashboard.html"
ANTIGRAVITY_UI = "com.google.antigravity/ui"
DASHBOARD_SCHEMA = "memory_os.dashboard/1"
RESOURCE_NOT_FOUND = -32002          # no constant in mcp 1.30.0 (types.py defines the JSON-RPC ones only)

# --------------------------------------------------------------------------------------------------- the tools
OPEN_DASHBOARD = "memory_open_dashboard"
LIST_ITEMS = "memory_list_items"
# The tools that exist for the app only: hidden as a block from a client without the UI capability (A2).
UI_TOOLS = frozenset({OPEN_DASHBOARD, LIST_ITEMS})
# What the dashboard (its bridge) and ``memory-os-admin ui`` may call, exactly (A4, D8): reads, the task CAS and the
# soft-delete by CAS. No other mutation, no status tool, no task creation, no tool taking the text of a fact.
APP_TOOLS = frozenset({OPEN_DASHBOARD, LIST_ITEMS, "memory_task_list", "memory_task_get", "memory_task_update",
                       "memory_timeline", "memory_search", "memory_forget"})
APP_MUTATIONS = frozenset({"memory_task_update", "memory_forget"})
# The only keys of ``memory_task_update``'s ``patch`` that ``memory-os-admin ui`` lets through (A30, D8 hardening).
APP_PATCH_KEYS = frozenset({"status", "reopen", "blocked_reason", "next_action", "resolution", "evidence"})
# ``_meta`` of the UI tools (A4 as corrected at Lot 3 closure, contract l. 152-155: ``memory_open_dashboard`` is visible
# to the model AND the app (default visibility) so that any SEP-1865 host can open the dashboard from a model call;
# ``memory_list_items`` is app-only; A23: no flat ``ui/resourceUri`` key, Antigravity entrypoints carry their ``type``
# only). Copied on use (:func:`tool_meta`): never handed out mutable.
TOOL_META = {
    OPEN_DASHBOARD: {"ui": {"resourceUri": DASHBOARD_URI},
                     ANTIGRAVITY_UI: {"entrypoints": [{"type": "aux_pane"}, {"type": "global"}]}},
    LIST_ITEMS: {"ui": {"visibility": ["app"]}},
}
UI_ANNOTATIONS = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
VIEWS = ("facts", "tasks", "timeline")
LIST_KINDS = ("fact", "summary", "procedure", "belief")     # what memory_list_items lists (never episodes nor docs)

# ------------------------------------------------------------------------- the bridge (postMessage, SEP-1865)
# Hand-written subset of the 4.4.0 bridge (decision "D6 without network"), to be checked against ext-apps 1.1.2 and the
# primary sources at Point B (names, ``protocolVersion``).
APPS_PROTOCOL_VERSION = "2026-01-26"
BRIDGE_REQUESTS = ("ui/initialize", "tools/call", "resources/read", "ping")
BRIDGE_VIEW_NOTIFICATIONS = ("ui/notifications/initialized", "ui/notifications/size-changed")
BRIDGE_HOST_NOTIFICATIONS = ("ui/notifications/tool-input", "ui/notifications/tool-result",
                             "ui/notifications/host-context-changed")

# ------------------------------------------------------------------------------------- the packaged HTML files
# Exactly the files of ``resources/ui/`` and their sha256 (A9, A10). Written by the UI build (``ui/build.mjs``),
# updated here in the same change; a file whose bytes differ is never served.
UI_FILES = {
    "dashboard.html": "ac9b9b3e3ba9dbfe71ec5c7c8ba1843d9b0f5dcbf757382f57aa5a6f4534b0d5",
    "admin_host.html": "7706182805c2cd68d28a94637a98288d9ab59fce01c7c5fe2452dca787ee763f",
}
DASHBOARD_FILE = "dashboard.html"
ADMIN_HOST_FILE = "admin_host.html"
MAX_BYTES = 256 * 1024               # THE size limit of a UI file, everywhere (A1)
BUDGET_BYTES = 128 * 1024            # the size budget each built file is tested against (test_ui_build_440)


class DashboardUnavailable(RuntimeError):
    """A packaged UI file is missing, too large, not strict UTF-8 or not its pinned bytes: it is never served."""


# ------------------------------------------------------------------------------------------------------ the gate
def client_supports_ui(capabilities) -> bool:
    """True only for the EXACT announcement: ``capabilities.extensions["io.modelcontextprotocol/ui"].mimeTypes`` is a
    list of strings that holds ``text/html;profile=mcp-app``. Everything else is False, as a block: no capabilities,
    no or malformed ``extensions``, an announcement under ``experimental`` only, ``mimeTypes`` as a string, another
    MIME type. ``capabilities``: a ``ClientCapabilities`` (``extensions`` is an extra field in mcp 1.30.0) or a dict."""
    if isinstance(capabilities, dict):
        raw = capabilities
    elif hasattr(capabilities, "model_dump"):
        raw = capabilities.model_dump()
    else:
        return False
    extensions = raw.get("extensions")
    entry = extensions.get(UI_EXTENSION) if isinstance(extensions, dict) else None
    mime_types = entry.get("mimeTypes") if isinstance(entry, dict) else None
    return (isinstance(mime_types, list) and all(isinstance(value, str) for value in mime_types)
            and UI_MIME in mime_types)


def session_ui(server) -> bool:
    """The gate for the request being served by ``server`` (an ``mcp`` low-level ``Server``). A session that knows its
    client (stdio, one session per process): that client's announcement. A request of the stateless HTTP transport
    (no client parameters, a Starlette request): True, the gate is delegated (A3). Anything else (no request, an
    unknown state): False."""
    try:
        context = server.request_context
    except LookupError:
        return False
    params = getattr(context.session, "client_params", None)
    if params is not None:
        return client_supports_ui(params.capabilities)
    return context.request is not None


def _ui_keyed(meta) -> bool:
    return isinstance(meta, dict) and any(key == "ui" or str(key).startswith("ui/") or key == ANTIGRAVITY_UI
                                          for key in meta)


def present_tools(tools, ui: bool) -> list:
    """The catalog as the client sees it: everything for a UI client; otherwise, as a block, without the
    :data:`UI_TOOLS` and without any tool whose ``_meta`` holds a UI key (``ui``, ``ui/...``, Antigravity's).
    ``tools``: ``mcp.types.Tool`` objects or their JSON dicts."""
    tools = list(tools)
    if ui:
        return tools

    def name(tool):
        return tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", None)

    def meta(tool):
        return tool.get("_meta") if isinstance(tool, dict) else getattr(tool, "meta", None)

    return [tool for tool in tools if name(tool) not in UI_TOOLS and not _ui_keyed(meta(tool))]


def dashboard_resource() -> Resource:
    """The dashboard as listed: constant, no ``_meta`` (the host's strictest default CSP applies), no ``size`` (listing
    reads no file)."""
    return Resource(uri=DASHBOARD_URI, name="memory-os-dashboard", title="Memory OS ai dashboard", mimeType=UI_MIME,
                    description="Local Memory OS ai dashboard (MCP App): facts, tasks and timeline. Self-contained HTML "
                                "without data; data come only from tool calls.")


def present_resources(ui: bool) -> list:
    """``resources/list``: the dashboard for a UI client, nothing otherwise (A2)."""
    return [dashboard_resource()] if ui else []


def with_ui_extension(capabilities):
    """``ServerCapabilities`` plus ``extensions["io.modelcontextprotocol/ui"] = {}`` (a new dict on every call; an
    extension already declared is kept). Static: the server always declares the extension it implements."""
    extra = getattr(capabilities, "model_extra", None) or {}
    extensions = dict(extra.get("extensions") or {})
    extensions[UI_EXTENSION] = {}
    return capabilities.model_copy(update={"extensions": extensions})


def tool_meta(name: str) -> dict:
    """A fresh copy of the ``_meta`` of a UI tool."""
    return copy.deepcopy(TOOL_META[name])


# ------------------------------------------------------------------------------------------------- the files
def _ui_source(name: str):
    return importlib.resources.files("memory_os_v4") / "resources" / "ui" / name


@lru_cache(maxsize=None)
def ui_bytes(name: str) -> bytes:
    """The bytes of a packaged UI file, only if they are exactly the pinned ones (size <= :data:`MAX_BYTES`, sha256 of
    :data:`UI_FILES`, strict UTF-8). Cached once verified; a failure is never cached and logs a fixed message (the
    file's name and the kind of failure, never a byte of it)."""
    expected = UI_FILES.get(name)
    if expected is None:
        raise DashboardUnavailable("unknown UI file")
    try:
        with _ui_source(name).open("rb") as source:
            data = source.read(MAX_BYTES + 1)
    except (OSError, ValueError, TypeError, ModuleNotFoundError):
        logger.error("UI file %s unavailable: missing", name)
        raise DashboardUnavailable("UI file missing") from None
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != expected:
        logger.error("UI file %s unavailable: integrity", name)
        raise DashboardUnavailable("UI file integrity")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        logger.error("UI file %s unavailable: encoding", name)
        raise DashboardUnavailable("UI file encoding") from None
    return data


def dashboard_html() -> str:
    """The text of ``ui://memory-os/dashboard.html`` (verified, see :func:`ui_bytes`)."""
    return ui_bytes(DASHBOARD_FILE).decode("utf-8")


# --------------------------------------------------------------------------------------------- the bootstrap
def fallback_text(project: str, view: str) -> str:
    """The readable fallback of ``memory_open_dashboard`` (English, deterministic, D24)."""
    return (f"Memory OS ai dashboard ({DASHBOARD_URI}), view {view}, project {project}. "
            "If your client does not display it, run `memory-os-admin ui` in a terminal to open it in a local browser. "
            "Text equivalents: memory_search (facts), memory_task_list (tasks), memory_timeline with view=changes "
            "(timeline).")


def bootstrap(project: str, view: str | None = None, *, config=None) -> dict:
    """The answer of ``memory_open_dashboard`` (A6), computed without any engine: from ``config`` (the loaded engine's,
    else ``Config.from_env()``). ``actions``: what the dashboard may offer; ``fact.forget`` always (compare-and-set on
    the item's revision), ``task.transition`` with the SQLite work state only."""
    if config is None:
        from .config import Config
        config = Config.from_env()
    view = view or VIEWS[0]
    work_state = bool(config.store_backend == "sqlite_s1" and config.work_state)
    return {"ok": True, "schema": DASHBOARD_SCHEMA, "dashboard": DASHBOARD_URI, "project": project, "view": view,
            "store": {"backend": config.store_backend, "work_state": work_state},
            "actions": ["fact.forget", *(["task.transition"] if work_state else [])],
            "text": fallback_text(project, view)}


def deployed() -> dict:
    """``capabilities.deployed()["mcp_app"]`` (A24, additive: a 4.3.x server has no such key). Constants only."""
    return {"extension": UI_EXTENSION, "resource": DASHBOARD_URI, "mime_type": UI_MIME,
            "sha256": UI_FILES[DASHBOARD_FILE], "ui_metadata": "client_capability", "http": "delegated"}
