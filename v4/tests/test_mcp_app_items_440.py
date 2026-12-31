"""4.4.0, Lot 3 (chantier 2; arbitrages A5, A6, A15, A24, A29, A31): the dashboard's bootstrap
(``memory_open_dashboard``), its listing (``memory_list_items``) and the controlled soft-delete (``memory_forget`` with
``expected_revision``), through the server's dispatch, on LEXICAL engines (SQLite; no model anywhere).

Times are written with an explicit offset and compared as instants (never as local strings): the module passes in
every time zone of the TZ gate.
"""
from __future__ import annotations

from datetime import datetime
import json
import os

import pytest

from memory_os_v4 import _winfs, mcp_app, server
from memory_os_v4.capabilities import deployed
from memory_os_v4.config import Config
from memory_os_v4.corrections import revision
from memory_os_v4.memory import MemoryV4

FIELDS = {"id", "kind", "text", "project", "tags", "keywords", "entities", "identity", "replaces", "invalidated_by",
          "source", "origin", "event_time", "valid_from", "valid_until", "created_at", "confidence", "revision"}


@pytest.fixture
def lexical(tmp_path, monkeypatch):
    """A lexical SQLite engine behind the server's dispatch (``open(**config)`` reopens one with other options)."""
    opened = []

    def open_engine(**config):
        engine = MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store"), **config))
        opened.append(engine)
        monkeypatch.setattr(server, "_engine", engine)
        monkeypatch.setattr(server, "get_engine", lambda **kwargs: engine)
        return engine

    monkeypatch.delenv("MEMORY_V4_PROJECT", raising=False)
    monkeypatch.delenv("MEMORY_V4_PROJECT_REGISTRY", raising=False)
    yield open_engine
    for engine in opened:
        engine.close()


def call(name, **arguments):
    return server.local_call(name, arguments)


def ok(name, **arguments):
    result = call(name, **arguments)
    assert result.get("ok") is not False, result
    return result


def fact(text, when, **extra):
    return {"text": text, "event_time": when, **extra}


def instant(value: str) -> float:
    return datetime.fromisoformat(value).timestamp()


def listed(**arguments):
    return ok("memory_list_items", **arguments)["items"]


def ids(**arguments):
    return [item["id"] for item in listed(**arguments)]


# ------------------------------------------------------------------------------------------------ bootstrap
def test_open_dashboard_is_engine_free_with_a_readable_fallback(tmp_path, monkeypatch):
    store = tmp_path / "never-created"
    monkeypatch.setattr(server, "_engine", None)
    monkeypatch.setenv("MEMORY_V4_DIR", str(store))
    monkeypatch.setenv("MEMORY_V4_PROJECT", "env-project")
    monkeypatch.setenv("MEMORY_V4_WRITE_MODE", "read_only")
    for name in ("MEMORY_V4_STORE_BACKEND", "MEMORY_V4_WORK_STATE", "MEMORY_V4_RETRIEVAL_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    result = ok("memory_open_dashboard")
    assert result == {"ok": True, "schema": "memory_os.dashboard/1", "dashboard": "ui://memory-os/dashboard.html",
                      "project": "env-project", "view": "facts", "store": {"backend": "jsonl", "work_state": False},
                      "actions": ["fact.forget"], "text": mcp_app.fallback_text("env-project", "facts")}
    assert "ui://memory-os/dashboard.html" in result["text"] and "memory-os-admin ui" in result["text"]
    monkeypatch.setenv("MEMORY_V4_STORE_BACKEND", "sqlite_s1")
    monkeypatch.setenv("MEMORY_V4_WORK_STATE", "1")
    result = ok("memory_open_dashboard", project="p2", view="timeline")
    assert (result["project"], result["view"]) == ("p2", "timeline")
    assert result["store"] == {"backend": "sqlite_s1", "work_state": True}
    assert result["actions"] == ["fact.forget", "task.transition"]
    for bad in ({"view": "graph"}, {"unknown": 1}, {"project": "x" * 513}):
        refused = call("memory_open_dashboard", **bad)
        assert refused["ok"] is False and "error" in refused
    assert server._engine is None and not store.exists()            # no store opened, nothing written


def test_open_dashboard_follows_the_loaded_engine(lexical):
    lexical(work_state=True)
    result = ok("memory_open_dashboard", project="*")
    assert result["store"] == {"backend": "sqlite_s1", "work_state": True} and result["project"] == "*"


def test_deployed_capabilities_carry_the_mcp_app_key_additively(lexical):
    engine = lexical()
    capabilities = deployed(engine, {"commit": None})
    assert capabilities["mcp_app"] == {"extension": "io.modelcontextprotocol/ui",
                                       "resource": "ui://memory-os/dashboard.html",
                                       "mime_type": "text/html;profile=mcp-app",
                                       "sha256": mcp_app.UI_FILES["dashboard.html"],
                                       "ui_metadata": "client_capability", "http": "delegated"}
    assert capabilities["write_guards"] == {"secret_guard": "secret-guard-v2"}


# ------------------------------------------------------------------------------------------------- listing
def test_list_items_newest_first_with_revisions_and_a_fixed_list_of_fields(lexical):
    engine = lexical()
    ok("memory_add_facts", project="P", facts=[
        fact("Alpha decision was taken.", "2026-01-02T00:00:00Z", item_id="a", tags=["decision"]),
        fact("Bravo summary of the week.", "2026-01-03T00:00:00+00:00", item_id="b", kind="summary"),
        fact("Charlie fact noted.", "2026-01-03T00:00:00Z", item_id="c", tags=["client:codex"]),
        fact("Delta procedure learned.", "2026-01-01T23:00:00-01:00", item_id="d", kind="procedure")])
    items = listed(project="P")
    assert [item["id"] for item in items] == ["b", "c", "a", "d"]        # -event_time, then id (b/c and a/d tie)
    for item in items:
        assert set(item) == FIELDS
        assert item["revision"] == revision(engine.store.get(item["id"]), engine.store)
    by_id = {item["id"]: item for item in items}
    assert instant(by_id["d"]["event_time"]) == instant("2026-01-02T00:00:00Z")
    assert instant(by_id["b"]["valid_from"]) == instant("2026-01-03T00:00:00Z")
    assert by_id["a"]["tags"] == ["decision"] and by_id["c"]["origin"] == "codex" and by_id["a"]["origin"] is None
    assert by_id["b"]["kind"] == "summary" and by_id["d"]["kind"] == "procedure"
    result = ok("memory_list_items", project="P")
    assert (result["has_more"], result["next_cursor"], result["provenance"]) == (
        False, None, "declarative_not_authenticated")


def test_list_items_filters_kinds_tags_ids_projects_and_hides_deleted_episodes(lexical):
    lexical()
    ok("memory_chat_save", project_label="P", summary="Session recap.", event_time="2026-02-01T00:00:00Z",
       messages=[{"role": "user", "content": "An episode that is never listed."}])
    ok("memory_add_facts", project="P", facts=[
        fact("Echo decision.", "2026-02-02T00:00:00Z", item_id="e", tags=["Decision", "x"]),
        fact("Foxtrot plain fact.", "2026-02-03T00:00:00Z", item_id="f"),
        fact("Golf belief.", "2026-02-04T00:00:00Z", item_id="g", kind="belief", tags=["DECISION"])])
    ok("memory_add_facts", project="Q", facts=[fact("Hotel other project.", "2026-02-05T00:00:00Z", item_id="h")])
    every = listed(project="P")
    assert {item["kind"] for item in every} == {"fact", "belief", "summary"}       # no episode
    assert ids(project="P", kinds=["fact"]) == ["f", "e"]
    assert ids(project="P", tags=["decision"]) == ["g", "e"]                       # case-insensitive, any of them
    assert ids(project="P", tags=["nope", "X"]) == ["e"]
    assert ids(project="P", ids=["e", "h", "unknown"]) == ["e"]                    # ids stay inside the scope
    assert ids(project="*", ids=["e", "h"]) == ["h", "e"]
    assert ids(project="Q") == ["h"]
    ok("memory_forget", project="P", item_id="f", reason="cleanup")
    assert "f" not in ids(project="P")
    for bad in ({"kinds": ["episode"]}, {"kinds": ["doc"]}, {"kinds": []}, {"tags": []}, {"tags": ["t"] * 9},
                {"ids": []}, {"ids": [str(n) for n in range(101)]}, {"limit": 0}, {"limit": 101}, {"query": "x"},
                {"cursor": "c" * 513}, {"at_time": "not-a-date"}):
        refused = call("memory_list_items", project="P", **bad)
        assert refused["ok"] is False, bad


def test_list_items_validity_at_a_time_and_superseded_items(lexical):
    lexical()
    ok("memory_add_facts", project="P", facts=[fact("Alice lives in Lyon.", "2026-01-01T00:00:00Z", item_id="old")])
    ok("memory_add_facts", project="P", facts=[fact("Alice lives in Paris.", "2026-03-01T00:00:00Z", item_id="new",
                                                    valid_from="2026-03-01T00:00:00Z", replaces=["old"])])
    both = {item["id"]: item for item in listed(project="P")}
    assert set(both) == {"old", "new"}                                  # without at_time: superseded ones too
    assert both["old"]["invalidated_by"] == "new" and both["new"]["replaces"] == ["old"]
    assert instant(both["old"]["valid_until"]) == instant("2026-03-01T00:00:00Z")
    assert ids(project="P", at_time="2026-02-01") == ["old"]
    assert ids(project="P", at_time="2026-02-28T23:59:59-23:00") == ["new"]   # = 2026-03-01T22:59:59Z
    assert ids(project="P", at_time="2026-04-01T00:00:00+02:00") == ["new"]
    assert ids(project="P", at_time="2025-12-31T23:59:59Z") == []
    naive = ok("memory_list_items", project="P", at_time="2026-02-01T12:00:00")
    assert [item["id"] for item in naive["items"]] == ["old"] and naive["time_notices"]


def test_list_items_pages_with_a_canonical_keyset_cursor(lexical):
    lexical()
    ok("memory_add_facts", project="P", facts=[
        fact(f"Item number {n} of the page test.", f"2026-05-0{1 + n // 2}T00:00:00Z", item_id=f"i{n}")
        for n in range(7)])
    expected = ids(project="P", limit=100)
    pages, cursor = [], None
    while True:
        page = ok("memory_list_items", project="P", limit=3, **({"cursor": cursor} if cursor else {}))
        pages.append([item["id"] for item in page["items"]])
        cursor = page["next_cursor"]
        assert page["has_more"] is (cursor is not None)
        if cursor is None:
            break
    assert [len(page) for page in pages] == [3, 3, 1] and sum(pages, []) == expected
    first = ok("memory_list_items", project="P", limit=3)["next_cursor"]
    import base64
    raw = base64.urlsafe_b64decode(first + "=" * (-len(first) % 4))
    value = json.loads(raw)
    spellings = [
        first + "=" * (-len(first) % 4 or 4),                                       # explicit padding
        first[:-1] + ("A" if first[-1] != "A" else "B"),                             # altered
        "!" + first,
        base64.urlsafe_b64encode(json.dumps({**value, "t": int(value["t"])}).encode()).decode().rstrip("="),
        base64.urlsafe_b64encode(json.dumps({**value, "v": 2}, separators=(",", ":"),
                                            sort_keys=True).encode()).decode().rstrip("="),
        base64.urlsafe_b64encode(json.dumps({**value, "x": 1}, separators=(",", ":"),
                                            sort_keys=True).encode()).decode().rstrip("="),
        base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("="),  # not canonical JSON
        base64.urlsafe_b64encode(b"[1, 2]").decode().rstrip("="),
        base64.urlsafe_b64encode(b"\xff\xfe").decode().rstrip("="),
        "",
    ]
    for spelling in spellings:
        refused = call("memory_list_items", project="P", limit=3, cursor=spelling)
        assert refused["ok"] is False and refused.get("code") == "cursor_invalid", (spelling, refused)


def test_list_items_masks_what_the_write_guard_would_refuse(lexical):
    engine = lexical()
    # Stored before 4.4.0 or by a path the guard does not see: the engine itself, not the dispatch. Built at run time.
    token = "gh" + "p_" + "ListItems" + "0123456789" * 3
    engine.add_facts([{"text": f"Deploy key is {token} for CI.", "item_id": "s", "tags": [f"k-{token}"],
                       "event_time": 1767225600.0}], project="P")
    engine.flush()
    [item] = listed(project="P")
    assert token not in json.dumps(item)
    assert item["text"] == "Deploy key is [secret:github_token] for CI."
    assert item["tags"] == ["k-[secret:github_token]"]
    assert item["revision"] == revision(engine.store.get("s"), engine.store)       # the CAS value is unmasked data's


def test_timeline_changes_redact_at_read_a_reason_stored_before_the_guard(lexical, monkeypatch):
    """A15 (contract l. 198; correction of the Lot 3 review): an event written by 4.3.x kept a ``reason`` that only the
    b4 heuristic screened; the change feed (the dashboard's Timeline shows ``reason``) gives ``[redacted]`` for what
    the 4.4.0 guard would refuse, and leaves a plain reason and the stored bytes as they are."""
    from memory_os_v4 import compensation
    engine = lexical()
    engine.add_facts([{"text": "Old key note.", "item_id": "a", "event_time": 1767225600.0},
                      {"text": "Plain note.", "item_id": "b", "event_time": 1767225600.0}], project="P")
    engine.flush()
    token = "github" + "_pat_" + "Timeline" + "0123456789" * 5        # synthetic, built at run time
    reason = f"rotated {token} yesterday"
    assert not compensation._b4_secret_like(reason) and compensation.secret_like(reason)
    with monkeypatch.context() as patch:                                 # a 4.3.x writer: the b4 heuristic only
        patch.setattr(compensation, "secret_like", compensation._b4_secret_like)
        ok("memory_forget", item_id="a", reason=reason, project="P", request_id="r-a")
    ok("memory_forget", item_id="b", reason="duplicate of a", project="P", request_id="r-b")
    stored = [row[0] for row in engine.store._connection.execute("SELECT record_json FROM change_events")]
    assert sum(token in raw for raw in stored) == 1                      # stored data are never rewritten
    for _ in range(2):                                                   # idempotent
        events = ok("memory_timeline", view="changes", project="P")["events"]
        assert [ev["reason"] for ev in events if ev["operation"] == "memory_forget"] == ["[redacted]", "duplicate of a"]
        assert token not in json.dumps(events)


def test_list_items_is_a_pure_read_and_works_in_a_read_only_window(lexical, tmp_path):
    engine = lexical()
    ok("memory_add_facts", project="P", facts=[fact("Read only fact.", "2026-06-01T00:00:00Z", item_id="r")])
    engine.flush()
    def files():
        # Size and modification time (no byte read of an open SQLite file: portable to Windows). The WAL index
        # (``-shm``) is shared memory that every SQLite reader updates and holds no data: left out.
        return {path: (path.stat().st_size, path.stat().st_mtime_ns) for path in (tmp_path / "store").rglob("*")
                if path.is_file() and not path.name.endswith("-shm")}

    before = files()
    receipts = engine.store._connection.execute("SELECT COUNT(*) FROM request_receipts").fetchone()[0]
    accesses = engine.store.get("r").access_count
    for _ in range(3):
        assert ids(project="P") == ["r"]
        assert ids(project="P", at_time="2026-06-02") == ["r"]
    assert engine.store._connection.execute("SELECT COUNT(*) FROM request_receipts").fetchone()[0] == receipts
    assert engine.store.get("r").access_count == accesses
    assert files() == before
    engine.close()
    lexical(write_mode="read_only")
    assert ids(project="P") == ["r"]
    refused = call("memory_forget", project="P", item_id="r", reason="no", request_id="ro",
                   expected_revision="0" * 64)
    assert refused["ok"] is False and refused["code"] == "maintenance_window"


def test_list_items_on_a_cold_server_asks_for_a_model_free_engine(tmp_path, monkeypatch):
    """The dispatch opens a cold server's store for this read as for the changes feed: ``get_engine(model_free=True)``
    (with the semantic profile: no encoder loaded, ``test_server_handlers``).

    The cold engine's options are read from the environment: every inherited ``MEMORY_V4_*`` option is removed first
    (the session's isolated ``MEMORY_V4_OPS_DIR`` kept), so the lexical profile sees its own defaults whatever the CI
    cell exports (the P1/TZ gates export ``MEMORY_V4_EMBED_MODEL=hash``, which that profile rightly refuses)."""
    for name in [name for name in os.environ if name.startswith("MEMORY_V4_") and name != "MEMORY_V4_OPS_DIR"]:
        monkeypatch.delenv(name)
    real, asked = server.get_engine, []
    monkeypatch.setattr(server, "_engine", None)
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: asked.append(kwargs) or real(**kwargs))
    monkeypatch.setenv("MEMORY_V4_DIR", str(tmp_path / "cold"))
    monkeypatch.setenv("MEMORY_V4_RETRIEVAL_PROFILE", "lexical")
    monkeypatch.setenv("MEMORY_V4_STORE_BACKEND", "sqlite_s1")
    try:
        assert ok("memory_list_items", project="P")["items"] == []
        assert asked == [{"model_free": True}] and server._engine is not None
    finally:
        server.set_engine(None)


def test_list_items_shows_code_anchors_only_when_the_item_has_some(lexical):
    """4.4.0, Lot 4 (K3, critique B3): the anchors written by ``memory_add_facts`` (no raw SQL any more: the listing
    reads the item, ``code_anchors.render``, JSONL and SQLite alike) are listed in canonical form, after a reopening
    too; an item without anchors has no key. The JSONL listing: ``test_code_anchors_jsonl_440``."""
    engine = lexical()
    anchors = [{"path": "src/app.py", "line": 12}, {"path": "src/app.py", "symbol": "main", "commit": "abcdef0"}]
    ok("memory_add_facts", project="P", facts=[fact("Anchored fact.", "2026-07-01T00:00:00Z", item_id="k",
                                                    code_anchors=anchors),
                                               fact("Plain fact.", "2026-07-02T00:00:00Z", item_id="p")])
    by_id = {item["id"]: item for item in listed(project="P")}
    assert by_id["k"]["code_anchors"] == anchors and "code_anchors" not in by_id["p"]
    assert by_id["k"]["revision"] == revision(engine.store.get("k"), engine.store)
    assert list(by_id["k"])[-1] == "code_anchors" and set(by_id["k"]) == FIELDS | {"code_anchors"}
    engine.close()
    lexical()
    assert {item["id"]: item.get("code_anchors") for item in listed(project="P")} == {"k": anchors, "p": None}


def test_list_items_resolves_projects_through_the_registry(lexical, tmp_path):
    registry = tmp_path / "projects.json"
    document = {"schema_version": 1, "projects": [{"id": "prj_a", "aliases": ["alpha"], "contexts": []}]}
    fd = _winfs.open(registry, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(json.dumps(document).encode())
    lexical(project_registry=str(registry))
    ok("memory_add_facts", project="alpha", facts=[fact("Registry fact.", "2026-08-01T00:00:00Z", item_id="z")])
    assert ids(project="prj_a") == ["z"] == ids(project="alpha")
    unknown = call("memory_list_items", project="nowhere")
    assert unknown["ok"] is False and unknown["code"] == "project_unknown"


# ---------------------------------------------------------------------------------- forget by compare-and-set
def test_forget_with_the_current_revision_soft_deletes_once(lexical):
    engine = lexical()
    ok("memory_add_facts", project="P", facts=[fact("To be forgotten.", "2026-09-01T00:00:00Z", item_id="t")])
    [item] = listed(project="P", ids=["t"])
    arguments = {"project": "P", "item_id": "t", "reason": "dashboard: forget", "request_id": "ui-1",
                 "expected_revision": item["revision"]}
    first = ok("memory_forget", **arguments)
    assert first["forgotten"] == ["t"] and engine.store.get("t").deleted is True
    assert call("memory_forget", **arguments) == first                                 # same request: replayed
    assert listed(project="P") == []


def test_a_stale_revision_forgets_nothing_and_its_retry_replays_the_conflict(lexical):
    engine = lexical()
    ok("memory_add_facts", project="P", facts=[fact("Kept fact.", "2026-09-02T00:00:00Z", item_id="k")])
    events = ok("memory_timeline", project="P", view="changes")["events"]
    before = revision(engine.store.get("k"), engine.store)
    arguments = {"project": "P", "item_id": "k", "reason": "dashboard: forget", "request_id": "ui-2",
                 "expected_revision": "0" * 64}
    conflict = call("memory_forget", **arguments)
    assert conflict == {"ok": False, "code": "revision_conflict", "outcome": "not_started", "forgotten": [],
                        "current_revision": before}
    assert engine.store.get("k").deleted is False and revision(engine.store.get("k"), engine.store) == before
    assert ok("memory_timeline", project="P", view="changes")["events"] == events      # nothing journaled
    assert call("memory_forget", **arguments) == conflict                              # the receipt replays it
    reused = call("memory_forget", **{**arguments, "expected_revision": before})
    assert reused["ok"] is False and engine.store.get("k").deleted is False            # same key, other payload
    assert ok("memory_forget", **{**arguments, "expected_revision": before, "request_id": "ui-3"})["forgotten"] == ["k"]


def test_forget_compare_and_set_requires_item_id_request_id_and_no_query(lexical):
    lexical()
    ok("memory_add_facts", project="P", facts=[fact("Guarded fact.", "2026-09-03T00:00:00Z", item_id="g")])
    good = {"project": "P", "item_id": "g", "reason": "r", "request_id": "q", "expected_revision": "a" * 64}
    for bad in ({"item_id": None}, {"request_id": None}, {"query": "Guarded", "confirm": True},
                {"expected_revision": "A" * 64}, {"expected_revision": "a" * 63}):
        arguments = {key: value for key, value in {**good, **bad}.items() if value is not None}
        refused = call("memory_forget", **arguments)
        assert refused["ok"] is False and "error" in refused, bad
        preflight = call("memory_request_status", operation="memory_forget", arguments=arguments)  # the relay's
        assert preflight["ok"] is False and preflight["code"] == "invalid_arguments", bad
    assert listed(project="P", ids=["g"])[0]["id"] == "g"


def test_forget_without_expected_revision_keeps_the_431_fingerprint(lexical):
    """A receipt written by 4.3.1 (its payload has no expected_revision) replays after the upgrade, unchanged."""
    engine = lexical()
    ok("memory_add_facts", project="P", facts=[fact("Legacy fact.", "2026-09-04T00:00:00Z", item_id="l")])
    arguments = {"project": "P", "item_id": "l", "reason": "legacy cleanup", "request_id": "old-forget"}
    payload = server.models.ForgetIn(**arguments).model_dump(
        mode="json", exclude={"request_id", "client_provenance", "expected_revision"})
    scope = server._request_scope("memory_forget", payload)
    old = engine.execute_request("memory_forget", scope, payload, "old-forget", lambda: {"forgotten": ["legacy"]})
    assert call("memory_forget", **arguments) == old == {"forgotten": ["legacy"]}
    assert engine.store.get("l").deleted is False                                      # replayed, not executed
    plain = ok("memory_forget", project="P", item_id="l", reason="4.3.1 call", request_id="new-forget")
    assert plain["forgotten"] == ["l"]


def test_docs_name_the_masked_fields_and_the_keys_of_the_listing(lexical):
    """Correction of the Lot 3 review: MCP_APP_v1.md names exactly the fields ``memory_list_items`` masks (the keys
    whose value goes through ``_masked`` in ``server._listed_item``), ARCHITECTURE.md every key of its answer, and the
    compare-and-set conflict of ``memory_forget`` as what it is (item unchanged, final receipt written)."""
    import ast
    import inspect
    import re
    import textwrap
    from pathlib import Path
    masked = set()
    source = textwrap.dedent(inspect.getsource(server._listed_item))
    # 4.4.0, Lot 4 (K3): the anchors are masked by code_anchors.render (validated again, then secret_guard.mask).
    if ("anchors = code_anchors.render(item.code_anchors).anchors" in source
            and 'out["code_anchors"] = anchors' in source):
        masked.add("code_anchors")
    for node in ast.walk(ast.parse(source)):
        pairs = zip(node.keys, node.values) if isinstance(node, ast.Dict) else ()
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
            pairs = [(node.targets[0].slice, node.value)]
        masked |= {key.value for key, value in pairs if isinstance(value, ast.Call)
                   and getattr(value.func, "id", None) == "_masked"}
    assert masked == {"text", "tags", "keywords", "entities", "identity", "source", "origin", "code_anchors"}
    docs = Path(__file__).resolve().parents[2] / "v4" / "docs"
    app = " ".join((docs / "MCP_APP_v1.md").read_text(encoding="utf-8").split())
    [listed] = re.findall(r"free-text field of an item \(([^)]*)\)", app)
    assert set(re.findall(r"`([a-z_]+)`", listed)) == masked
    rows = {line.split("|")[1].strip(): line for line in (docs / "ARCHITECTURE.md").read_text(encoding="utf-8")
            .splitlines() if line.startswith("| memory_")}
    lexical()
    answer = ok("memory_list_items", project="P")
    assert all(key in rows["memory_list_items (app)"] for key in answer)
    assert "nothing written" not in rows["memory_forget"] and "final receipt written" in rows["memory_forget"]
