"""4.5.0, Lot 4: the internal authorization seam: what each tool, MCP operation and HTTP route may do, decided in one
place, refused by default.

Three tables, each entry in one class: ``read`` (reads the memory, or says how the server is), ``write`` (adds to the memory
or changes it), ``admin`` (maintenance of a whole store, or the counters of the whole server).

- :data:`TOOL_ACCESS`, every tool. ``server._dispatch`` asks :func:`refusal` once per call, before the arguments are
  validated and before the engine.
- :data:`OPERATION_ACCESS`, every MCP operation that has a handler: the catalogs, the one resource (the packaged page of
  the dashboard), ``ping``; ``tools/call`` is decided tool by tool (:data:`TOOL`). ``server._MemoryServer`` asks
  :func:`operation_refusal` before each request is handled, on stdio and HTTP alike. ``initialize`` and the notifications
  of the session are answered by the SDK itself; a method without a handler stays "Method not found", as before.
- :data:`ROUTE_ACCESS`, every HTTP route, after the token: ``/health``, ``/ready``, ``/metrics``, and ``/mcp``, which carries
  the operations above (:data:`OPERATIONS`). A path is not a route: the class is attached to the very route that the server
  registers (``http_security.RouteClasses``, by :func:`route_class`), and ``http_security.ClassifiedRoutes`` asks
  :func:`route_refusal` for the class of the route a request would reach. Any other route has none, whatever its path. A
  path that reaches no route is answered by the router (404, or a redirection), nothing served.

An operation is bound the same way to the handler that ``server`` registered (``server._MemoryServer.classify_handlers``): the
SDK lets a later registration replace one silently. A tool is not: its class is that of its NAME, which is what a caller
calls; ``server.TOOL_HANDLERS`` holds one handler per name, so that another one is a change of the tool, not an addition.

What is registered but not in its table is refused, whoever calls (``tool_unclassified``, ``operation_unclassified``,
``route_unclassified``); ``test_authorization_450`` fails when a tool, an operation or a route is added without a class.

The caller is refused by default too: :data:`principal` is empty until an identified local entry says who calls. The 4.5.0
knows ONE principal, :data:`LOCAL_OWNER`, the user of this machine, who holds every class, so that the local behaviour is
unchanged. It is named by the transports, the guard once the token is verified and the stdio process, and by
``server.local_call`` (and the ``local_call`` of the scripts) for code of this process that calls a tool itself: in the
package, ``--selfcheck`` alone, which plays the tools on a throwaway store of its own (``test_secret_guard_selfcheck_440``). Nowhere
else: ``server.dispatch`` names nobody, and a call without a caller is refused (``caller_undefined``). A transport of 5.0.0
that forgot to name its caller would serve nothing. The HTTP token stays required before any of this.
"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass

READ, WRITE, ADMIN = "read", "write", "admin"
CLASSES = (READ, WRITE, ADMIN)
TOOL = "tool"               # an operation decided tool by tool, by :data:`TOOL_ACCESS`
OPERATIONS = "operations"   # a route that carries MCP operations, decided one by one by :data:`OPERATION_ACCESS`

TOOL_ACCESS: dict[str, str] = {
    "memory_session_brief": READ, "memory_search": READ, "memory_get_context": READ, "memory_timeline": READ,
    "memory_block_get": READ, "memory_list_documents": READ, "memory_search_occurrences": READ, "memory_status": READ,
    "memory_request_status": READ, "memory_task_get": READ, "memory_task_list": READ, "memory_task_preview": READ,
    "memory_open_dashboard": READ, "memory_list_items": READ,
    "memory_chat_save": WRITE, "memory_add_facts": WRITE, "memory_block_set": WRITE,
    "memory_block_compare_and_set": WRITE, "memory_task_create": WRITE, "memory_task_update": WRITE,
    "memory_forget": WRITE, "memory_ingest": WRITE,
    "memory_consolidate": ADMIN, "memory_compact": ADMIN, "memory_migrate_v3": ADMIN,
}

OPERATION_ACCESS: dict[str, str] = {
    "ping": READ, "tools/list": READ, "tools/call": TOOL, "resources/list": READ, "resources/templates/list": READ,
    "resources/read": READ,
}

ROUTE_ACCESS: dict[str, str] = {"/health": READ, "/ready": READ, "/metrics": ADMIN, "/mcp": OPERATIONS}
READING = frozenset({"GET", "HEAD"})    # the methods of a plain route whose path is classified


@dataclass(frozen=True)
class Principal:
    name: str
    access: frozenset


LOCAL_OWNER = Principal("local-owner", frozenset(CLASSES))
# Who calls, as the transport established it; None: nobody said, so nothing is served.
principal: ContextVar[Principal | None] = ContextVar("memory_os_v4_principal", default=None)


def _caller_refusal(needed: str | None) -> dict | None:
    """None when a caller was established and holds ``needed`` (None: any established caller)."""
    caller = principal.get()
    if caller is None:
        return {"ok": False, "code": "caller_undefined", "outcome": "not_started",
                "error": "No caller was established for this call; it is refused by default."}
    if needed is not None and needed not in caller.access:
        return {"ok": False, "code": "access_denied", "outcome": "not_started",
                "error": f"This call needs the {needed!r} access."}
    return None


def refusal(tool: str) -> dict | None:
    """None when the established caller may call ``tool``; otherwise the answer of the call, nothing executed."""
    needed = TOOL_ACCESS.get(tool)
    if needed not in CLASSES:
        return {"ok": False, "code": "tool_unclassified", "outcome": "not_started",
                "error": "This tool has no access class; it is refused by default."}
    return _caller_refusal(needed)


def operation_refusal(method) -> dict | None:
    """The same for an MCP operation: ``tools/call`` needs a caller here and is then decided by :func:`refusal`."""
    needed = OPERATION_ACCESS.get(method) if isinstance(method, str) else None
    if needed == TOOL:
        return _caller_refusal(None)
    if needed not in CLASSES:
        return {"ok": False, "code": "operation_unclassified", "outcome": "not_started",
                "error": "This operation has no access class; it is refused by default."}
    return _caller_refusal(needed)


def route_class(path, methods=None) -> str | None:
    """The class that a route registered by the server takes, from its path as declared and its methods (None: all of them,
    as for a mount); None when it has none. A class of the table is that of a route which only reads (:data:`READING`),
    ``operations`` that of a mount."""
    needed = ROUTE_ACCESS.get(path) if isinstance(path, str) else None
    if needed == OPERATIONS:
        return needed if methods is None else None
    return needed if needed in CLASSES and methods is not None and READING.issuperset(methods) else None


def route_refusal(needed) -> dict | None:
    """The same for an HTTP route, by the class attached to it (None: it has none): ``/mcp`` needs a caller here, then each
    operation is decided."""
    if needed == OPERATIONS:
        return _caller_refusal(None)
    if needed not in CLASSES:
        return {"ok": False, "code": "route_unclassified", "outcome": "not_started",
                "error": "This route has no access class; it is refused by default."}
    return _caller_refusal(needed)
