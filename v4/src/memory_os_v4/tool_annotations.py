"""4.5.0, Lot 3: the MCP annotations of every tool, one table for the server and the relay (no import of the engine).

What the hints claim is tested (``test_pure_reads_450``): 100 calls of a tool marked ``readOnlyHint`` leave every table of
the store, its logical digest and ``total_changes`` as they were. ``destructiveHint: false`` means "only adds": the two
save tools are ``true`` because ``replaces`` and a ``single`` identity close an existing fact (decision D5). No tool
reaches an open world: the memory is a closed, local domain. A hint informs a client, it authorizes nothing.

A tool missing from this table cannot be listed (``server._tool`` raises), which fails the test suite.
"""
from __future__ import annotations

from .mcp_app import LIST_ITEMS, OPEN_DASHBOARD, UI_ANNOTATIONS


def _write(*, destructive: bool, idempotent: bool = False) -> dict:
    return {"readOnlyHint": False, "destructiveHint": destructive, "idempotentHint": idempotent, "openWorldHint": False}


# ``idempotentHint`` has no meaning for a read (MCP): it is not given.
_READ = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}

TOOL_ANNOTATIONS: dict[str, dict] = {
    "memory_session_brief": _READ,
    "memory_search": _READ,
    "memory_get_context": _READ,
    "memory_timeline": _READ,
    "memory_block_get": _READ,
    "memory_list_documents": _READ,
    "memory_search_occurrences": _READ,
    "memory_status": _READ,
    "memory_request_status": _READ,
    "memory_task_get": _READ,
    "memory_task_list": _READ,
    "memory_task_preview": _READ,
    OPEN_DASHBOARD: UI_ANNOTATIONS,
    LIST_ITEMS: UI_ANNOTATIONS,
    "memory_chat_save": _write(destructive=True),           # D5: ``replaces`` closes a fact
    "memory_add_facts": _write(destructive=True),           # D5
    "memory_ingest": _write(destructive=False),
    "memory_task_create": _write(destructive=False),
    "memory_migrate_v3": _write(destructive=False, idempotent=True),    # deterministic ids
    "memory_block_set": _write(destructive=True),
    "memory_block_compare_and_set": _write(destructive=True),
    "memory_task_update": _write(destructive=True),
    "memory_forget": _write(destructive=True),
    "memory_consolidate": _write(destructive=True),
    "memory_compact": _write(destructive=True),
}
