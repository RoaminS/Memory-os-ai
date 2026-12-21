"""4.5.0, Lot 3: the annotations of the 25 tools (``tool_annotations``), the same on the server, over stdio and in the
relay's local catalog, and the sealed plain catalog of 4.5.0 (``fixtures/mcp_app/plain_catalog_v2.json``; v1, the
catalog of 4.3.1, stays sealed in ``test_mcp_app_440``). A tool without annotation, or not classified here, fails.

That ``readOnlyHint: true`` is TRUE is proved on real stores by ``test_pure_reads_450``. No port, no child process.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import ui_client_440 as ui
from memory_os_v4 import branding, maintenance, mcp_app, models, server, tool_annotations
from memory_os_v4.ops import durable_relay, relay

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "mcp_app" / "plain_catalog_v2.json"
PLAIN_CATALOG_V2_SHA256 = "dcf34a55e450cc9add18253be801cca066ef0f2222d6185affc37cb2633460ce"
READS = {"memory_session_brief", "memory_search", "memory_get_context", "memory_timeline", "memory_block_get",
         "memory_list_documents", "memory_search_occurrences", "memory_status", "memory_request_status",
         "memory_task_get", "memory_task_list", "memory_task_preview", "memory_open_dashboard", "memory_list_items"}
ADDS = {"memory_ingest", "memory_task_create", "memory_migrate_v3"}
DESTRUCTIVE = {"memory_chat_save", "memory_add_facts",      # D5: ``replaces`` closes an existing fact
               "memory_block_set", "memory_block_compare_and_set", "memory_task_update", "memory_forget",
               "memory_consolidate", "memory_compact"}


def wire(tools) -> list:
    return [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools]


def server_tools() -> list:
    return wire(server._tool(name, cls) for name, cls in server.TOOL_MODELS.items())


def test_every_tool_is_annotated_and_classified_here():
    assert set(tool_annotations.TOOL_ANNOTATIONS) == set(server.TOOL_MODELS) == READS | ADDS | DESTRUCTIVE
    assert len(server.TOOL_MODELS) == 25 == len(READS) + len(ADDS) + len(DESTRUCTIVE)
    hints = {tool["name"]: tool["annotations"] for tool in server_tools()}
    assert all(value["openWorldHint"] is False for value in hints.values())
    for name in READS:
        expected = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}
        if name in mcp_app.UI_TOOLS:
            expected["idempotentHint"] = True                                   # unchanged since 4.4.0
        assert hints[name] == expected, name
    for name in ADDS | DESTRUCTIVE:
        assert hints[name] == {"readOnlyHint": False, "destructiveHint": name in DESTRUCTIVE,
                               "idempotentHint": name == "memory_migrate_v3", "openWorldHint": False}, name


def test_the_hints_agree_with_the_policies_of_the_server_and_of_the_relay():
    mutations = {name for name, cls in server.TOOL_MODELS.items() if issubclass(cls, models.MutationIn)}
    read_only = {name for name, value in tool_annotations.TOOL_ANNOTATIONS.items() if value["readOnlyHint"]}
    assert read_only == maintenance.READ_OPERATIONS == durable_relay.READS == set(server.TOOL_MODELS) - mutations


def test_a_tool_without_annotation_cannot_be_listed(monkeypatch):
    monkeypatch.setitem(server.TOOL_MODELS, "memory_new_tool", models.StatusIn)
    with pytest.raises(KeyError, match="memory_new_tool"):
        server_tools()


def test_the_relay_shows_the_same_hints_with_and_without_its_upstream():
    local = {tool["name"]: tool["annotations"] for tool in wire(relay.local_catalog())}
    assert local == tool_annotations.TOOL_ANNOTATIONS
    catalog = relay.SessionToolCatalog()
    [own] = wire(catalog.tools(True))                                   # nothing read yet: its own descriptor only
    assert own["name"] == "memory_request_status" and own["annotations"] == local["memory_request_status"]
    catalog.use(relay.local_catalog())
    assert {tool["name"]: tool["annotations"] for tool in wire(catalog.tools(True))} == local


def test_the_plain_catalog_of_450_is_sealed():
    data = FIXTURE.read_bytes()
    assert hashlib.sha256(data).hexdigest() == PLAIN_CATALOG_V2_SHA256
    tools = wire(mcp_app.present_tools([server._tool(name, cls) for name, cls in server.TOOL_MODELS.items()], False))
    assert all(tool.pop("icons") == wire(branding.tool_icons()) for tool in tools)      # held by test_branding_450
    assert ui.fixture_bytes(tools) == data and len(tools) == 23
    v1 = json.loads(FIXTURE.with_name("plain_catalog_v1.json").read_bytes())
    assert [tool["name"] for tool in tools] == [tool["name"] for tool in v1]


def test_read_only_tools_are_exactly_the_read_class_of_the_authorization_seam():
    """Lot 4 classifies every tool (``authorization.TOOL_ACCESS``): what says ``readOnlyHint`` is what needs ``read``."""
    from memory_os_v4 import authorization
    assert set(authorization.TOOL_ACCESS) == set(tool_annotations.TOOL_ANNOTATIONS)
    read_only = {name for name, hints in tool_annotations.TOOL_ANNOTATIONS.items() if hints["readOnlyHint"]}
    assert read_only == {name for name, needed in authorization.TOOL_ACCESS.items() if needed == authorization.READ}
