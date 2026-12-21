"""4.4.0, Lot 4 (contract chantier 5; D11, D17; arbitrages K1-K8): ``code_anchors``, pointers from a fact to the code.

LEXICAL module (arbitrage T1 of Lot 2): SQLite engines of the lexical profile (``Config.lexical``, no model), pure
tests, and the JSONL ``Store`` used directly, without an engine nor an encoder; it runs in the six cells, Windows
included, with no skip, no marker and no native test (no operating-system operation is involved). The JSONL engine
(semantic profile, hash encoder) is in ``test_code_anchors_jsonl_440``.

- Step 0 (K2): ``fixtures/code_anchors/compat_v1.json``, sealed from ``07c2725`` before any change of Lot 4 (and
  checked identical from ``c2c5d9e``) by ``code_anchors_compat_440``: without anchors, ``memory_add_facts``,
  ``memory_chat_save``, ``memory_search``, the request fingerprints, the stored records and the revision of an item are
  byte-identical; the input schemas differ by the anchors only.
- Input (K1): validation by a parametrized table, fail-closed in block, on a cold server too; ``secret_guard``.
- Storage and every rewrite (K2): SQLite records (supersession, forget, access flush, corrections, compensation,
  consolidation, migration from JSONL, semantic export, online backup and reopening), the JSONL ``Store``, and the
  4.3.1 behaviours (K6) pinned: SQLite keeps the anchors, JSONL loses them.
- Never ranked, never in the brief (D17); rendered by ``code_anchors.render`` (K3) in ``memory_search`` (K4) and
  ``memory_list_items``.
- Lot 4 correction (reviews securite-donnees, compat-donnees): ``fixtures/code_anchors/records_v1.json`` seals the
  VALUES of the head records (not only their keys) from ``07c2725``; the default-ignorable code points (a table of
  Unicode 15.1 written here, independent of the product) are refused in a path and a symbol; the request fingerprint
  holds the canonical anchors (an optional anchor key added later keeps it); a compensation restores stored anchors by
  the reading rule or refuses with ``source_not_restorable``; the docs state the deduplication rule and the 4.3.1
  limits.

Credential-shaped values are built by concatenation at run time. Times carry an offset (the TZ gate).
"""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

import code_anchors_compat_440 as compat
from memory_os_v4 import Config, MemoryV4, code_anchors, models, retrieval, secret_guard, server
from memory_os_v4.corrections import revision
from memory_os_v4.idempotency import RequestConflictError, RequestJournal
from memory_os_v4.memory import index_text, lexical_index_tokens
from memory_os_v4.store import MemoryItem, Store

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "code_anchors" / "compat_v1.json"
RECORDS = FIXTURE.with_name("records_v1.json")
ROOT = Path(__file__).resolve().parents[2]
# sha256 of the fixture's bytes, as written from 07c2725 (Lot 3 committed) before any change of Lot 4.
COMPAT_SHA256 = "29c408168b86f3cf716995352b90d74dba1fac8880cb3581b7753530c0b8ca69"
# sha256 of records_v1.json, written from a tree rebuilt from 07c2725 by ``git show`` (Lot 4 correction).
RECORDS_SHA256 = "4fb4f59947df90399c1aee9a13421d11fc9be1710f859bd6653baff4f3c96acb"
# Default_Ignorable_Code_Point of Unicode 15.1 (DerivedCoreProperties-15.1.0.txt), copied here as the oracle: the
# product's own constant is never the reference of its test.
DEFAULT_IGNORABLE_15_1 = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180D),
    (0x180E, 0x180E), (0x180F, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x2064), (0x2065, 0x2065),
    (0x2066, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0000), (0xE0001, 0xE0001), (0xE0002, 0xE001F),
    (0xE0020, 0xE007F), (0xE0080, 0xE00FF), (0xE0100, 0xE01EF), (0xE01F0, 0xE0FFF),
)
GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"
KEY = "api_key=" + "Synth3tic" + "Value9"
ANCHORS = [{"path": "src/billing/service.py", "symbol": "Billing.run", "line": 42, "commit": "0123abcd"},
           {"path": "docs/BILLING.md"}]
OTHER = [{"path": "src/billing/other.py"}]
NOW = compat.NOW


@pytest.fixture
def served(tmp_path, monkeypatch):
    """A lexical SQLite engine behind the server's dispatch; ``open_engine(name, **config)`` opens (or reopens) one."""
    opened = []

    def open_engine(name="store", **config):
        engine = MemoryV4(config=Config.lexical(data_dir=str(tmp_path / name), **config))
        opened.append(engine)
        monkeypatch.setattr(server, "_engine", engine)
        monkeypatch.setattr(server, "get_engine", lambda **kwargs: engine)
        return engine

    for name in compat.ISOLATING:
        monkeypatch.delenv(name, raising=False)
    yield open_engine
    for engine in opened:
        engine.close()


def call(name, **arguments):
    return server.local_call(name, arguments)


def ok(name, **arguments):
    result = call(name, **arguments)
    assert result.get("ok") is not False, result
    return result


def fact(text, item_id, when="2026-01-10T08:00:00Z", **extra):
    return {"text": text, "item_id": item_id, "event_time": when, **extra}


def versions(engine, item_id):
    return engine.store.raw_history(item_id)


def null_anchors_everywhere(engine, item_id):
    return engine.store._connection.execute(
        "SELECT count(*) FROM item_versions WHERE item_id=? AND json_extract(record_json,'$.code_anchors') IS NOT NULL",
        (item_id,)).fetchone()[0] == 0


def iso(seconds_ago):
    return datetime.fromtimestamp(time.time() - seconds_ago, timezone.utc).isoformat()


def strip_anchor_schema(schema: dict, fact: str) -> dict:
    schema = copy.deepcopy(schema)
    schema["$defs"][fact]["properties"].pop("code_anchors")
    schema["$defs"].pop("CodeAnchorIn")
    return schema


# ------------------------------------------------------------------------------------------- step 0: compatibility
def test_the_compat_fixture_is_sealed_and_canonical():
    data = FIXTURE.read_bytes()
    assert hashlib.sha256(data).hexdigest() == COMPAT_SHA256
    document = json.loads(data)
    assert compat.fixture_bytes(document) == data and document["base"] == "07c2725"
    assert "code_anchors" not in data.decode() and "CodeAnchorIn" not in data.decode()


def test_without_anchors_writes_search_fingerprints_and_records_are_byte_identical(tmp_path, monkeypatch):
    for name in compat.ISOLATING:
        monkeypatch.delenv(name, raising=False)
    sealed = json.loads(FIXTURE.read_bytes())
    now = compat.reference(tmp_path / "now")
    for key in ("fingerprints", "outputs", "records", "item", "base"):
        assert now[key] == sealed[key], key
    for name, payload in sealed["fingerprints"].items():
        assert compat.fingerprint(name, now["fingerprints"][name]["payload"]) == payload["fingerprint"]
    # The schemas: the search is unchanged; each write differs by exactly the optional anchors (K5).
    assert now["schemas"]["SearchIn"] == sealed["schemas"]["SearchIn"]
    for name, fact_def in (("AddFactsIn", "FactAddIn"), ("ChatSaveIn", "FactIn")):
        schema = getattr(models, name).model_json_schema()
        assert compat.schema_digest(strip_anchor_schema(schema, fact_def)) == sealed["schemas"][name]
    assert set(now["schemas"]) == set(sealed["schemas"])


def test_without_anchors_the_head_records_keep_their_values(tmp_path, monkeypatch):
    """compat_v1 seals the KEYS of the head records; records_v1 their values (volatile ones normalized, never
    dropped), written by the same calls from 07c2725: a value regression of the write path is caught here."""
    for name in compat.ISOLATING:
        monkeypatch.delenv(name, raising=False)
    data = RECORDS.read_bytes()
    assert hashlib.sha256(data).hexdigest() == RECORDS_SHA256
    sealed = json.loads(data)
    assert compat.fixture_bytes(sealed) == data and sealed["base"] == "07c2725" and "code_anchors" not in data.decode()
    assert {item_id: sorted(record) for item_id, record in sealed["records"].items()} == json.loads(
        FIXTURE.read_bytes())["records"]
    assert all(record[key] == "<volatile>" for record in sealed["records"].values()
               for key in compat.VOLATILE_RECORD_KEYS)
    assert compat.records_document(tmp_path / "now") == sealed


def test_an_item_with_anchors_records_them_last_and_the_brief_view_omits_them():
    item = dataclasses.replace(compat.frozen_item(), code_anchors=copy.deepcopy(ANCHORS))
    record = item.to_dict()
    assert list(record)[-1] == "code_anchors" and record["code_anchors"] == ANCHORS
    assert list(item.to_dict(with_anchors=False)) == list(compat.frozen_item().to_dict())
    assert revision(item) != revision(compat.frozen_item())                 # anchors are part of the CAS value
    assert MemoryItem.from_dict(record) == item and MemoryItem.from_dict(record).to_dict() == record


# ------------------------------------------------------------------------------------------------- validation (K1)
ACCEPTED = [
    [{"path": "src/app.py", "symbol": "App.main", "line": 12, "commit": "abcdef0"}],
    [{"path": "src/app.py"}],
    [{"path": "docs/résumé été.md", "symbol": "Résumé général"}],
    [{"path": ".github/workflows/ci.yml", "line": 1}, {"path": "a", "line": code_anchors.MAX_LINE}],
    [{"path": "x" * 256, "symbol": "s" * 200, "commit": "f" * 64}],
    [{"path": f"src/m{i}.py"} for i in range(8)],
    [{"path": "src/app.py", "line": 3}, {"path": "src/app.py", "line": 4}],
]


@pytest.mark.parametrize("anchors", ACCEPTED)
def test_valid_anchors_are_accepted_in_canonical_form(anchors):
    parsed = models.FactIn(text="Anchored.", code_anchors=anchors)
    assert [anchor.canonical() for anchor in parsed.code_anchors] == anchors
    assert code_anchors.normalize(anchors) == anchors
    assert code_anchors.render(anchors) == (anchors, 0)
    assert models.FactAddIn(text="Anchored.", code_anchors=anchors).model_dump(exclude_none=True)[
        "code_anchors"] == anchors


REFUSED_PATHS = ["/etc/x", "../x", "a/../b", "./a", "a//b", "a/", "", ".", "..", "a/.", "C:/x", "C:x", "c:\\x",
                 "a\\b", "\\\\srv\\s", "~/x", "https://h/p", " a", "a ", "a\n", "a\tb", "a\u200bb", "a\u00a0b",
                 "a\u2028b", "a\x00b", "a`b", "x" * 257, 3, None, ["a"],
                 # default-ignorable but printable (review securite-donnees): CGJ, variation selectors, fillers
                 "a\u034fb", "a\ufe0fb", "a\ufe00b", "a\U000e0100b", "a\u3164b", "a\u115fb", "a\uffa0b", "a\u17b4b",
                 "a\u180bb"]


@pytest.mark.parametrize("path", REFUSED_PATHS)
def test_an_invalid_path_refuses_the_whole_fact(path):
    anchors = [{"path": "src/ok.py"}, {"path": path}]
    with pytest.raises(ValidationError) as caught:
        models.FactIn(text="Anchored.", code_anchors=anchors)
    assert caught.value.errors(include_input=False)[0]["loc"][:3] == ("code_anchors", 1, "path")
    with pytest.raises(ValueError, match="^invalid code_anchors$"):
        code_anchors.normalize(anchors)
    assert code_anchors.render(anchors) == ([{"path": "src/ok.py"}], 1)


REFUSED = [
    [{"path": "a", "file": "b"}],                                  # unknown key (extra="forbid")
    [{"path": "a", "line": 0}], [{"path": "a", "line": -1}], [{"path": "a", "line": True}],
    [{"path": "a", "line": "12"}], [{"path": "a", "line": 1.5}], [{"path": "a", "line": 10_000_001}],
    [{"path": "a", "commit": "ABCDEF0"}], [{"path": "a", "commit": "abcdef"}], [{"path": "a", "commit": "a" * 65}],
    [{"path": "a", "commit": "abcdefg"}], [{"path": "a", "commit": "0123abcd\n"}], [{"path": "a", "commit": 1234567}],
    [{"path": "a", "symbol": ""}], [{"path": "a", "symbol": "s" * 201}], [{"path": "a", "symbol": "a\nb"}],
    [{"path": "a", "symbol": "a`b"}], [{"path": "a", "symbol": " a"}], [{"path": "a", "symbol": "a\u200b"}],
    [{"path": "a", "symbol": "run\u034f"}], [{"path": "a", "symbol": "r\ufe0fun"}], [{"path": "a", "symbol": "\u3164x"}],
    [{"path": f"src/m{i}.py"} for i in range(9)],                  # more than 8
    [{"path": "a", "line": 3}, {"line": 3, "path": "a"}],          # the same anchor twice
    {"path": "a"}, "src/app.py", [["src/app.py"]], [{}],
]


@pytest.mark.parametrize("anchors", REFUSED)
def test_invalid_anchors_refuse_the_fact_with_a_fixed_message(anchors):
    with pytest.raises(ValidationError) as caught:
        models.FactIn(text="Anchored.", code_anchors=anchors)
    errors = caught.value.errors(include_input=False)
    assert errors and all(error["loc"][0] == "code_anchors" for error in errors)
    with pytest.raises(ValueError, match="^invalid code_anchors$"):
        code_anchors.normalize(anchors)


def test_every_default_ignorable_code_point_is_refused_in_a_path_and_a_symbol():
    """The oracle is the table of this module (Unicode 15.1), not the product's constant: a code point missing from
    ``code_anchors.IGNORABLE_RANGES`` that ``isprintable`` lets through is caught. A token cut by one of them, that
    the guard would not see, is refused as an anchor (input) and hidden by ``render`` (stored before)."""
    for first, last in DEFAULT_IGNORABLE_15_1:
        for code in range(first, last + 1):
            for anchor in ({"path": "src/a" + chr(code) + "b.py"}, {"path": "src/a.py", "symbol": "A" + chr(code) + "b"}):
                with pytest.raises(ValueError, match="^invalid code_anchors$"):
                    code_anchors.normalize([anchor])
                assert code_anchors.render([anchor]) == ([], 1), hex(code)
    cut = "src/" + GH[:8] + "\u034f" + GH[8:] + ".py"
    assert not secret_guard.DEFAULT.matches(cut)                                  # the blind spot of the guard
    with pytest.raises(ValidationError):
        models.FactIn(text="Anchored.", code_anchors=[{"path": cut}])
    for kept in ("docs/r\u00e9sum\u00e9.md", "src/\u6f22\u5b57.py", "src/a-b_c.d/e f.py", "src/\U0001f469.py"):
        assert code_anchors.normalize([{"path": kept}]) == [{"path": kept}]


def test_an_empty_list_is_the_same_as_absent():
    assert models.FactIn(text="x", code_anchors=[]).code_anchors is None
    assert "code_anchors" not in models.FactIn(text="x", code_anchors=[]).model_dump(exclude_none=True)
    assert code_anchors.normalize([]) == code_anchors.normalize(None) == []
    with pytest.raises(ValidationError):
        models.MessageIn(role="user", content="x", code_anchors=ANCHORS)       # facts only (K1)


def test_the_canonical_form_drops_none_and_orders_the_keys():
    given = [{"commit": "0123abcd", "line": 42, "symbol": "Billing.run", "path": "src/billing/service.py"},
             {"path": "docs/BILLING.md", "symbol": None, "line": None}]
    assert code_anchors.normalize(given) == ANCHORS
    assert [list(anchor) for anchor in code_anchors.normalize(given)] == [list(code_anchors.KEYS), ["path"]]


def test_the_schema_declares_the_anchor_model_closed_and_bounded():
    schema = models.FactIn.model_json_schema()
    assert schema["$defs"]["CodeAnchorIn"]["additionalProperties"] is False
    assert schema["$defs"]["CodeAnchorIn"]["required"] == ["path"]
    assert schema["properties"]["code_anchors"]["anyOf"][0]["maxItems"] == code_anchors.MAX_ANCHORS
    assert "dosaygo" not in json.dumps(schema)                              # K7: no credit in what the model reads
    assert "code_anchors" not in json.dumps(models.MessageIn.model_json_schema())


# ------------------------------------------------------------------------------- fail-closed, cold and preflight
def test_an_invalid_anchor_is_refused_on_a_cold_server_without_opening_a_store(tmp_path, monkeypatch, caplog):
    cold = tmp_path / "cold-store"
    monkeypatch.setenv("MEMORY_V4_DIR", str(cold))
    monkeypatch.setattr(server, "_engine", None)
    asked = []
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: asked.append(kwargs))
    marker = "MARKER-abs-path"
    caplog.set_level(logging.DEBUG)
    for name, arguments in (
            ("memory_add_facts", {"project": "p", "request_id": "c1",
                                  "facts": [{"text": "Anchored.", "code_anchors": [{"path": "/" + marker}]}]}),
            ("memory_chat_save", {"project_label": "p", "messages": [{"role": "user", "content": "Hi."}],
                                  "facts": [{"text": "Anchored.", "code_anchors": [{"path": "/" + marker}]}]})):
        result = call(name, **arguments)
        assert result["ok"] is False and "code anchor path" in result["error"]
    assert asked == [] and server._engine is None and not cold.exists()
    assert marker not in caplog.text and "facts.0.<key>.0.<key>" in caplog.text     # declared names only (F4)


def test_the_preflight_answers_invalid_arguments_with_the_anchor_path(served):
    served()
    arguments = {"project": "p", "facts": [{"text": "Anchored.", "code_anchors": [{"path": "../x"}]}]}
    answer = call("memory_request_status", operation="memory_add_facts", arguments=arguments)
    assert answer["code"] == "invalid_arguments" and answer["outcome"] == "not_started"
    assert answer["validation_errors"][0]["path"] == ["facts", 0, "code_anchors", 0, "path"]
    assert "../x" not in json.dumps(answer)


def test_the_engine_refuses_an_invalid_batch_before_any_write(served):
    engine = served()
    with pytest.raises(ValueError, match="^invalid code_anchors$"):
        engine.add_facts([{"text": "First, valid.", "item_id": "v1"},
                          {"text": "Second, invalid.", "code_anchors": [{"path": "C:/x"}]}], project="P")
    assert engine.store.get("v1") is None
    assert engine.store._connection.execute("SELECT count(*) FROM item_versions").fetchone()[0] == 0


# -------------------------------------------------------------------------------------------- secret_guard (K1)
@pytest.mark.parametrize("tool", ["memory_add_facts", "memory_chat_save"])
@pytest.mark.parametrize("anchor,field,pattern", [
    ({"path": "src/" + GH + ".py"}, "path", "github_token"),
    ({"path": "src/app.py", "symbol": KEY}, "symbol", "credential_assignment"),
])
def test_a_secret_in_an_anchor_is_refused_before_any_write(served, caplog, tool, anchor, field, pattern):
    engine = served()
    facts = [{"text": "Clean statement.", "code_anchors": [anchor]}]
    arguments = ({"project": "p", "request_id": "s1", "facts": facts} if tool == "memory_add_facts" else
                 {"project_label": "p", "request_id": "s1", "messages": [{"role": "user", "content": "Hi."}],
                  "facts": facts})
    caplog.set_level(logging.DEBUG)
    result = call(tool, **arguments)
    assert result["code"] == "secret_detected" and result["outcome"] == "not_started"
    assert result["findings"] == [{"field": f"facts.0.code_anchors.0.{field}", "pattern": pattern}]
    assert call("memory_request_status", operation=tool, arguments=arguments) == result
    counts = [engine.store._connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
              for table in ("item_versions", "request_receipts", "change_events")]
    assert counts == [0, 0, 0] and engine.store.all(include_deleted=True) == []
    secret = anchor.get("symbol") if field == "symbol" else GH
    assert secret not in json.dumps(result) and secret not in caplog.text


# -------------------------------------------------------------------------------------------- storage, SQLite (K2)
def test_anchors_are_stored_canonical_and_unanchored_records_never_gain_the_key(served):
    engine = served(maintenance_mode="apply")
    ok("memory_add_facts", project="P", facts=[
        fact("Plain billing fact one.", "plain-1"), fact("Plain billing fact two.", "plain-2"),
        fact("Plain billing office is in Lyon.", "plain-old"),
        fact("Anchored billing fact one.", "anch-1", code_anchors=ANCHORS),
        fact("Anchored billing fact two.", "anch-2", code_anchors=OTHER),
        fact("Anchored billing office is in Paris.", "anch-old",
             code_anchors=[{"line": 7, "path": "src/office.py"}])])
    stored = json.loads(engine.store._connection.execute(
        "SELECT json_extract(record_json,'$.code_anchors') FROM item_versions WHERE item_id='anch-1'").fetchone()[0])
    assert stored == ANCHORS and engine.store.get("anch-1").code_anchors == ANCHORS
    ok("memory_search", query="billing fact office", project="P")                  # access flush
    ok("memory_forget", project="P", item_id="plain-2", reason="cleanup")
    ok("memory_forget", project="P", item_id="anch-2", reason="cleanup")
    ok("memory_add_facts", project="P", facts=[
        fact("Plain billing office moved to Nice.", "plain-new", "2026-02-10T08:00:00Z", replaces=["plain-old"]),
        fact("Anchored billing office moved to Nice.", "anch-new", "2026-02-10T08:00:00Z", replaces=["anch-old"])])
    result = engine.consolidate(dry_run=False, project="P")                        # decay rewrites importance
    assert result["decayed"] >= 1
    for item_id in ("plain-1", "plain-2", "plain-old", "plain-new", "anch-new"):
        assert null_anchors_everywhere(engine, item_id), item_id
    assert len(versions(engine, "plain-2")) >= 2 and len(versions(engine, "plain-old")) >= 2
    expected = {"anch-1": ANCHORS, "anch-2": OTHER, "anch-old": [{"path": "src/office.py", "line": 7}]}
    for item_id, anchors in expected.items():
        history = versions(engine, item_id)
        assert len(history) >= 2 and all(record["code_anchors"] == anchors for record in history), item_id
        assert engine.store.get(item_id).code_anchors == anchors
    assert engine.store.get("anch-2").deleted and engine.store.get("anch-old").invalidated_by == "anch-new"
    assert engine.store.check_integrity()
    engine.close()
    reopened = served()
    assert {item_id: reopened.store.get(item_id).code_anchors for item_id in expected} == expected
    assert reopened.store.check_integrity()


def test_a_431_rewrite_on_sqlite_keeps_the_anchors_and_the_revision(served):
    """K6: 4.3.1 rebuilds the item without the field (``from_dict`` drops it) and writes ``to_dict()`` without the
    key; ``append_many`` merges the previous record: the anchors survive, the revision is the same (C3, C4)."""
    engine = served()
    ok("memory_add_facts", project="P", facts=[fact("Anchored statement.", "a", code_anchors=ANCHORS)])
    record = versions(engine, "a")[-1]
    legacy = MemoryItem.from_dict({key: value for key, value in record.items() if key != "code_anchors"})
    assert legacy.code_anchors == [] and "code_anchors" not in legacy.to_dict()
    assert revision(legacy, engine.store) == revision(engine.store.get("a"), engine.store)
    legacy.deleted = True
    engine.store.append(legacy)                                                     # what 4.3.1's forget writes
    assert versions(engine, "a")[-1]["code_anchors"] == ANCHORS and versions(engine, "a")[-1]["deleted"] is True
    assert engine.store.check_integrity()


def test_the_jsonl_store_keeps_the_anchors_and_a_431_rewrite_loses_them(tmp_path):
    """K6, the JSONL ``Store`` itself (no engine, no encoder): the anchors survive a reload and the access flush; a
    rewrite by 4.3.1 (the item rebuilt without the field) LOSES them: the documented limit, pinned."""
    root = tmp_path / "jsonl"
    store = Store(root)
    anchored = MemoryItem(id="j1", kind="fact", text="Anchored.", project="P", code_anchors=copy.deepcopy(ANCHORS))
    store.append_many([anchored, MemoryItem(id="j2", kind="fact", text="Plain.", project="P")])
    lines = [json.loads(line) for line in (root / "items.jsonl").read_text(encoding="utf-8").splitlines()]
    assert lines[0]["code_anchors"] == ANCHORS and "code_anchors" not in lines[1]
    store = Store(root)
    store.touch("j1")
    store.flush_access()
    store = Store(root)
    assert store.get("j1").code_anchors == ANCHORS and store.get("j1").access_count == 1
    assert store.get("j2").code_anchors == [] and store.check_integrity()
    # 4.5.0 (Lot 3): the access flush writes no version any more, so the version of j1 is still the first line.
    [record] = [row for row in map(json.loads, (root / "items.jsonl").read_text(encoding="utf-8").splitlines())
                if row["id"] == "j1"]
    legacy = MemoryItem.from_dict({key: value for key, value in record.items() if key != "code_anchors"})
    store.append(legacy)                                                            # 4.3.1 on JSONL: last record wins
    assert Store(root).get("j1").code_anchors == [] and Store(root).check_integrity()


def test_the_migration_from_jsonl_and_the_semantic_export_keep_the_anchors(tmp_path):
    """``sqlite_migrate``: the JSONL lines are copied as they are (``record_json``), then exported back from the
    records; no engine is opened (no profile, no encoder)."""
    from memory_os_v4.ops.sqlite_backup import readonly
    from memory_os_v4.sqlite_migrate import export, migrate
    source = tmp_path / "jsonl-source"
    Store(source).append_many([
        MemoryItem(id="m1", kind="fact", text="Anchored.", project="P", event_time=1.7e9, created_at=1.7e9,
                   code_anchors=copy.deepcopy(ANCHORS)),
        MemoryItem(id="m2", kind="fact", text="Plain.", project="P", event_time=1.7e9, created_at=1.7e9)])
    (source / "writer.lock").write_bytes(b"")
    target = tmp_path / "migrated"
    migrate(source, target, apply=True)
    connection = readonly(target / "store.sqlite3", sealed=True)                  # closed: no WAL
    try:
        heads = {item_id: json.loads(record) for item_id, record in connection.execute(
            "SELECT item_id, record_json FROM item_versions ORDER BY item_id")}
    finally:
        connection.close()
    assert heads["m1"]["code_anchors"] == ANCHORS and "code_anchors" not in heads["m2"]
    assert MemoryItem.from_dict(heads["m1"]).code_anchors == ANCHORS
    exported = tmp_path / "semantic-export"
    export(target, exported)
    records = [json.loads(line) for line in (exported / "items.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["code_anchors"] for r in records if r["id"] == "m1"] == [ANCHORS]
    assert all("code_anchors" not in r for r in records if r["id"] == "m2")
    assert Store(exported).get("m1").code_anchors == ANCHORS


def test_the_online_backup_and_the_reopened_copy_keep_the_anchors(served, tmp_path):
    from memory_os_v4.ops.sqlite_backup import inventory, readonly, snapshot
    engine = served()
    ok("memory_add_facts", project="P", facts=[fact("Anchored statement.", "a", code_anchors=ANCHORS),
                                               fact("Plain statement.", "p")])
    ok("memory_forget", project="P", item_id="a", reason="forgotten before the backup")
    copy_dir = tmp_path / "backup-copy"
    copy_dir.mkdir()
    pinned = snapshot(engine.store.db_path, copy_dir / "store.sqlite3")
    connection = readonly(copy_dir / "store.sqlite3", sealed=True)                # a standalone copy
    try:
        assert inventory(connection) == pinned                     # its check reads every version (from_dict)
        stored = [json.loads(row[0]) for row in connection.execute(
            "SELECT json_extract(record_json,'$.code_anchors') FROM item_versions WHERE item_id='a'")]
    finally:
        connection.close()
    assert stored == [ANCHORS, ANCHORS]
    engine.close()
    restored = served("backup-copy")                                # the copy reopened as a store
    assert restored.store.get("a").code_anchors == ANCHORS and restored.store.get("a").deleted
    assert null_anchors_everywhere(restored, "p") and restored.store.check_integrity()


# ---------------------------------------------------------------------------------------------- request replay (K2)
def test_a_replay_with_the_same_anchors_is_identical_and_other_anchors_conflict(served):
    engine = served()
    first_args = {"project": "P", "request_id": "r1", "facts": [fact("Replayed statement.", "r1", code_anchors=ANCHORS)]}
    first = ok("memory_add_facts", **copy.deepcopy(first_args))
    assert call("memory_add_facts", **copy.deepcopy(first_args)) == first
    reordered = copy.deepcopy(first_args)
    reordered["facts"][0]["code_anchors"] = [dict(reversed(list(anchor.items()))) for anchor in ANCHORS]
    assert call("memory_add_facts", **reordered) == first                          # same anchors, other key order
    changed = copy.deepcopy(first_args)
    changed["facts"][0]["code_anchors"] = OTHER
    assert "different operation or payload" in call("memory_add_facts", **changed)["error"]
    plain = {"project": "P", "request_id": "r2", "facts": [fact("Plain replayed statement.", "r2")]}
    done = ok("memory_add_facts", **copy.deepcopy(plain))
    empty = copy.deepcopy(plain)
    empty["facts"][0]["code_anchors"] = []
    assert call("memory_add_facts", **empty) == done                                # [] is absent
    assert [it.id for it in engine.store.all(include_deleted=True)] == ["r1", "r2"]
    assert engine.store.get("r1").code_anchors == ANCHORS


def test_the_fingerprint_holds_canonical_anchors_so_a_later_optional_key_keeps_it(served, monkeypatch):
    """Review compat-donnees: the canonical payload of an anchored fact holds no None sub-key; a version that adds
    an optional anchor key (simulated: the dumped input gains ``end_line: None``) computes the same fingerprint, so
    the retry of a 4.4.0 request replays its receipt instead of a conflict."""
    engine = served()
    received = []
    execute = engine.execute_request

    def capture(operation, scope, payload, request_id, action, **options):
        received.append(copy.deepcopy(payload))
        return execute(operation, scope, payload, request_id, action, **options)

    monkeypatch.setattr(engine, "execute_request", capture)
    anchors = [{"path": "src/a.py"}, ANCHORS[0], {"path": "src/b.py", "line": 7}]
    arguments = {"project": "P", "request_id": "fp1", "facts": [fact("Fingerprinted statement.", "fp1",
                                                                     code_anchors=anchors)]}
    first = ok("memory_add_facts", **copy.deepcopy(arguments))
    assert received[-1]["facts"][0]["code_anchors"] == anchors                    # pinned: no None sub-key
    assert all(None not in anchor.values() for anchor in received[-1]["facts"][0]["code_anchors"])
    dump = models.AddFactsIn.model_dump

    def with_a_later_key(self, *args, **kwargs):
        dumped = dump(self, *args, **kwargs)
        for entry in dumped.get("facts") or ():
            for anchor in entry.get("code_anchors") or ():
                anchor["end_line"] = None
        return dumped

    monkeypatch.setattr(models.AddFactsIn, "model_dump", with_a_later_key)
    assert call("memory_add_facts", **copy.deepcopy(arguments)) == first           # replayed, not a conflict
    assert received[-1] == received[-2]
    assert compat.fingerprint("memory_add_facts", received[-1]) == compat.fingerprint("memory_add_facts", received[-2])
    assert [it.id for it in engine.store.all(include_deleted=True)] == ["fp1"]


def test_the_jsonl_request_journal_gives_the_same_verdicts_on_the_canonical_payload(served, tmp_path, monkeypatch):
    engine = served()
    received = []

    def capture(operation, scope, payload, request_id, action, **options):
        received.append(copy.deepcopy(payload))                 # the canonical payload; nothing is executed
        return {}

    monkeypatch.setattr(engine, "execute_request", capture)
    base = {"project": "P", "facts": [fact("Journal statement.", "j1")]}
    for anchors in (ANCHORS, OTHER, [], None):
        arguments = copy.deepcopy(base)
        if anchors is not None:
            arguments["facts"][0]["code_anchors"] = anchors
        call("memory_add_facts", **arguments)
    anchored, other, empty, absent = received
    assert empty == absent and "code_anchors" not in absent["facts"][0]
    assert anchored["facts"][0]["code_anchors"][0]["path"] == ANCHORS[0]["path"]
    journal = RequestJournal(tmp_path)
    scope = '["project", "P"]'
    assert journal.execute(scope, "q1", "memory_add_facts", anchored, lambda: {"r": 1}, lambda: None) == {"r": 1}
    assert journal.execute(scope, "q1", "memory_add_facts", copy.deepcopy(anchored), pytest.fail, lambda: None) == {
        "r": 1}
    with pytest.raises(RequestConflictError):
        journal.execute(scope, "q1", "memory_add_facts", other, pytest.fail, lambda: None)
    assert journal.execute(scope, "q2", "memory_add_facts", absent, lambda: {"r": 2}, lambda: None) == {"r": 2}
    assert journal.execute(scope, "q2", "memory_add_facts", empty, pytest.fail, lambda: None) == {"r": 2}


# ----------------------------------------------------------------------------- corrections and compensation (K2)
def test_a_controlled_correction_carries_and_binds_the_anchors(served):
    engine = served()
    ok("memory_add_facts", project="P", facts=[fact("The office is in Lyon.", "old")])
    target = {"old": revision(engine.store.get("old"), engine.store)}
    replacing = fact("The office is in Paris.", "new", "2026-02-10T08:00:00Z", replaces=["old"])
    plain = ok("memory_add_facts", project="P", mode="preview", reason="Moved.", facts=[replacing])
    assert "code_anchors" not in plain["prepared_facts"][0]
    preview = ok("memory_add_facts", project="P", mode="preview", reason="Moved.",
                 facts=[{**replacing, "code_anchors": ANCHORS}])
    assert preview["prepared_facts"][0]["code_anchors"] == ANCHORS
    assert preview["preview_digest"] != plain["preview_digest"] and preview["expected_revisions"] == target
    controls = {"project": "P", "mode": "apply", "reason": "Moved.", "expected_revisions": target,
                "preview_digest": preview["preview_digest"], "confirmed_impacts": ["old"]}
    mismatch = call("memory_add_facts", request_id="c0", facts=[{**replacing, "code_anchors": OTHER}], **controls)
    assert mismatch["code"] == "impact_mismatch" and engine.store.get("new") is None
    applied = ok("memory_add_facts", request_id="c1", facts=preview["prepared_facts"], **controls)
    assert applied["added"] == ["new"] and engine.store.get("new").code_anchors == ANCHORS
    assert engine.store.get("old").invalidated_by == "new" and null_anchors_everywhere(engine, "old")


def test_a_compensation_restores_the_historical_anchors_unless_the_call_gives_some(served):
    engine = served()
    engine.add_facts([{"item_id": "old", "text": "Service uses port 8000.", "event_time": time.time() - 120,
                       "code_anchors": ANCHORS}], project="P")
    rev = revision(engine.store.get("old"), engine.store)
    fixed = ok("memory_add_facts", project="P", request_id="first", reason="Mistake.", expected_revisions={"old": rev},
               facts=[{"item_id": "new", "text": "Service uses port 9000.", "event_time": iso(60),
                       "replaces": ["old"]}])
    mark = {"audit_id": fixed["audits"][0]["audit_id"], "restore_id": "old", "restore_revision": rev}
    restore = {"text": "Service uses port 8000.", "compensates": mark, "replaces": ["new"]}
    own = ok("memory_add_facts", project="P", mode="preview", reason="Restore.",
             facts=[{**restore, "code_anchors": OTHER}])
    assert own["prepared_facts"][0]["code_anchors"] == OTHER
    preview = ok("memory_add_facts", project="P", mode="preview", reason="Restore.", facts=[restore])
    assert preview["prepared_facts"][0]["code_anchors"] == ANCHORS
    applied = ok("memory_add_facts", project="P", mode="apply", reason="Restore.", request_id="comp",
                 facts=preview["prepared_facts"], expected_revisions=preview["expected_revisions"],
                 preview_digest=preview["preview_digest"], confirmed_impacts=["new"])
    assert engine.store.get(applied["added"][0]).code_anchors == ANCHORS
    assert engine.store.get("old").code_anchors == ANCHORS and engine.store.check_integrity()


DAMAGED_RESTORES = [
    ([{"path": "src/svc.py", "line": 3, "end_line": 9}], [{"path": "src/svc.py", "line": 3}]),   # a later key: dropped
    ([{"line": 3, "path": "src/svc.py", "symbol": None}], [{"path": "src/svc.py", "line": 3}]),  # canonical again
    ("x", None), ([1], None), ([{"path": "/abs.py"}], None), ([{"path": "a.py"}, {"path": "a.py"}], None),
    ([{"path": f"src/m{i}.py"} for i in range(9)], None), ([{"path": "src/a\u034fb.py"}], None),
]


@pytest.mark.parametrize("stored, restored", DAMAGED_RESTORES)
def test_a_compensation_reads_stored_anchors_by_the_reading_rule_or_refuses_with_a_stable_code(served, stored,
                                                                                               restored):
    """Review compat-donnees: the restored fact gets the stored anchors projected on the known keys and validated
    again (``code_anchors.restorable``), never a raw copy that the apply would refuse; a stored value that does not
    validate refuses the preview with ``source_not_restorable`` (never a raw ValueError); anchors given by the call
    still restore the fact."""
    engine = served()
    engine.add_facts([{"item_id": "old", "text": "Service uses port 8000.", "event_time": time.time() - 120}],
                     project="P")
    damaged = engine.store.get("old")
    damaged.code_anchors = copy.deepcopy(stored)                    # written by the engine API, outside the model
    engine.store.append(damaged)
    rev = revision(engine.store.get("old"), engine.store)
    fixed = ok("memory_add_facts", project="P", request_id="first", reason="Mistake.", expected_revisions={"old": rev},
               facts=[{"item_id": "new", "text": "Service uses port 9000.", "event_time": iso(60),
                       "replaces": ["old"]}])
    mark = {"audit_id": fixed["audits"][0]["audit_id"], "restore_id": "old", "restore_revision": rev}
    restore = {"text": "Service uses port 8000.", "compensates": mark, "replaces": ["new"]}
    preview = call("memory_add_facts", project="P", mode="preview", reason="Restore.", facts=[restore])
    if restored is None:
        assert preview == {"ok": False, "code": "source_not_restorable",
                           "error": "the code anchors of the restored version are not valid",
                           "outcome": "not_started"}
        restore = {**restore, "code_anchors": OTHER}               # the call's own anchors restore it all the same
        preview = ok("memory_add_facts", project="P", mode="preview", reason="Restore.", facts=[restore])
        restored = OTHER
    assert preview["prepared_facts"][0]["code_anchors"] == restored
    applied = ok("memory_add_facts", project="P", mode="apply", reason="Restore.", request_id="comp",
                 facts=preview["prepared_facts"], expected_revisions=preview["expected_revisions"],
                 preview_digest=preview["preview_digest"], confirmed_impacts=["new"])
    assert engine.store.get(applied["added"][0]).code_anchors == restored
    assert versions(engine, "old")[-1]["code_anchors"] == stored and engine.store.check_integrity()


def test_restorable_is_render_without_mask_nor_omission():
    assert code_anchors.restorable(None) == code_anchors.restorable([]) == []
    assert code_anchors.restorable(ANCHORS) == ANCHORS == code_anchors.render(ANCHORS).anchors
    assert code_anchors.restorable([{"path": "src/" + GH + ".py"}]) == [{"path": "src/" + GH + ".py"}]   # unmasked
    for bad in ("x", {"path": "a"}, [None], [{"path": "/a"}], [{"symbol": "s"}], [{"path": "a"}] * 2):
        with pytest.raises(ValueError, match="^invalid code_anchors$"):
            code_anchors.restorable(bad)


# ------------------------------------------------------------------------------------- never ranked (D17), dedup
def test_anchors_never_enter_the_indexed_text_nor_the_lexical_tokens():
    plain = MemoryItem(id="i", kind="fact", text="Billing runs nightly.", project="P", keywords=["billing"])
    anchored = dataclasses.replace(plain, code_anchors=[{"path": "src/zyxwvut_module.py", "symbol": "Zyx.run"}])
    for config in (Config(), Config.lexical(), Config(index_keywords=True, bm25_profile="legacy")):  # 3 BM25 texts
        assert index_text(anchored, config) == index_text(plain, config)
        assert lexical_index_tokens(anchored, config) == lexical_index_tokens(plain, config)


def test_search_never_matches_an_anchor_and_scores_ignore_them(served, monkeypatch):
    engine = served()
    monkeypatch.setattr(retrieval, "time", SimpleNamespace(time=lambda: NOW))
    ok("memory_add_facts", project="P", facts=[
        fact("Billing runs nightly on the blue cluster.", "b1",
             code_anchors=[{"path": "src/zyxwvut_module.py", "symbol": "Qwerty.uiop"}]),
        fact("Billing reports go to finance.", "b2", "2026-01-11T08:00:00Z", code_anchors=ANCHORS),
        fact("Billing alerts page the on-call engineer.", "b3", "2026-01-12T08:00:00Z")])
    assert ok("memory_search", query="zyxwvut_module", project="P")["hits"] == []
    assert ok("memory_search", query="Qwerty uiop", project="P")["hits"] == []
    before = ok("memory_search", query="billing cluster finance engineer", project="P")["hits"]
    by_id = {hit["id"]: hit for hit in before}
    assert by_id["b2"]["code_anchors"] == ANCHORS and "code_anchors" not in by_id["b3"]
    assert list(by_id["b2"])[-2:] == ["revision", "code_anchors"]
    for item in engine.store.all(include_deleted=True):
        item.code_anchors = []                                                     # in memory only
    after = ok("memory_search", query="billing cluster finance engineer", project="P")["hits"]
    assert [{k: v for k, v in hit.items() if k != "code_anchors"} for hit in before] == after


def test_an_identical_fact_with_other_anchors_is_deduped_without_merging_them(served):
    engine = served()
    ok("memory_add_facts", project="P", facts=[fact("The deploy runs on Friday.", "d1", code_anchors=ANCHORS)])
    again = ok("memory_add_facts", project="P", facts=[fact("The deploy runs on Friday.", "d2", code_anchors=OTHER)])
    assert again["added"] == [] and again["deduped"] == ["d1"]
    assert engine.store.get("d2") is None and engine.store.get("d1").code_anchors == ANCHORS


def test_the_docs_state_the_deduplication_rule_and_the_431_limits():
    """Review compat-donnees (M17, K6): a deduplicated statement does not record the anchors of the new call (no
    notice); 4.3.1 keeps the anchors of existing SQLite items but creates statements without any (a compensation
    included); on JSONL the revisions of anchored items differ and the anchors are lost at the first rewrite."""
    architecture = " ".join((ROOT / "v4" / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8").split()).lower()
    docstring = " ".join(code_anchors.__doc__.split()).lower()
    for text in (architecture, docstring):
        assert "the anchors of the new call are" in text and "not recorded" in text and "replaces=[" in text
        assert "4.3.1 creates has none" in text and "compensation" in text
        assert "revision of an anchored item differs" in text and "first rewrite" in text


# --------------------------------------------------------------------------------------------------- rendering (K3)
def test_context_brief_and_timeline_never_show_anchors(served, monkeypatch):
    """D17: the same answers with the anchors and after they are cleared in memory (the stored records keep them, so
    the revisions are unchanged): nothing of them reaches the context, the brief (compact, detailed, expand) or the
    timeline."""
    engine = served()
    monkeypatch.setattr(retrieval, "time", SimpleNamespace(time=lambda: NOW))
    ok("memory_add_facts", project="P", facts=[
        fact("Billing runs nightly on the blue cluster.", "b1", code_anchors=ANCHORS, tags=["todo"]),
        fact("Billing reports go to finance.", "b2", "2026-01-11T08:00:00Z")])

    def briefs():
        detailed = call("memory_session_brief", project="P", mode="detailed")
        detailed.pop("stats")                                       # store statistics: each call adds a receipt
        return [json.dumps(call("memory_session_brief", project="P"), sort_keys=True),
                json.dumps(detailed, sort_keys=True),
                json.dumps(call("memory_session_brief", project="P", mode="detailed", expand=["b1", "b2"]),
                           sort_keys=True)]

    context = ok("memory_get_context", query="billing cluster finance", project="P")
    history = ok("memory_timeline", query="billing cluster", project="P")
    with_anchors = briefs()                                         # no search between the two series of briefs
    for item in engine.store.all(include_deleted=True):
        item.code_anchors = []
    assert briefs() == with_anchors
    assert all("code_anchors" not in text and "src/billing" not in text for text in with_anchors)
    assert '"b1"' in with_anchors[2]
    assert ok("memory_get_context", query="billing cluster finance", project="P") == context
    assert "src/billing" not in json.dumps(context) and "b1" in json.dumps(context)
    assert history["items"] and all("code_anchors" not in entry for entry in history["items"])


def test_listing_and_search_render_stored_anchors_tolerantly_and_masked(served):
    """Records written by the engine API outside the input model (a damaged or a future record): nothing raises;
    an invalid anchor is left out; an unknown key is dropped; a credential stored outside the guard is masked."""
    engine = served()
    ok("memory_add_facts", project="P", facts=[fact(f"Rendered statement {name}.", name, f"2026-01-1{i}T08:00:00Z")
                                               for i, name in enumerate(("bad", "abs", "future", "secret", "many"))])
    damaged = {"bad": "x", "abs": [{"path": "/abs"}], "future": [{"path": "src/a.py", "future": 1}],
               "secret": [{"path": "src/" + GH + ".py", "symbol": KEY}],
               "many": [{"path": f"src/m{i}.py"} for i in range(10)]}
    for item_id, value in damaged.items():
        item = engine.store.get(item_id)
        item.code_anchors = value
        engine.store.append(item)
    listed = {item["id"]: item.get("code_anchors") for item in ok("memory_list_items", project="P")["items"]}
    expected = {"bad": None, "abs": None, "future": [{"path": "src/a.py"}],
                "secret": [{"path": "src/[secret:github_token].py", "symbol": "api_key=[secret:credential_assignment]"}],
                "many": [{"path": f"src/m{i}.py"} for i in range(8)]}
    assert listed == expected
    hits = {hit["id"]: hit.get("code_anchors") for hit in ok("memory_search", query="rendered statement",
                                                               project="P", top_k=10)["hits"]}
    assert hits == expected
    assert GH not in json.dumps(listed) and versions(engine, "secret")[-1]["code_anchors"] == damaged["secret"]


def test_render_is_tolerant_counts_what_it_hides_and_masks_after_validating():
    assert code_anchors.render(None) == ([], 0) and code_anchors.render([]) == ([], 0)
    assert code_anchors.render("x") == ([], 1) and code_anchors.render({"path": "a"}) == ([], 1)
    shown = code_anchors.render([1, None, "a", ["a"], {"path": ["a"]}, {"path": 3}, {"path": "/abs"},
                                 {"path": "ok.py", "x": 1, "line": None}, {"path": "ok.py"}, {"path": "b.py"}])
    assert shown == code_anchors.Rendered([{"path": "ok.py"}, {"path": "b.py"}], 8)
    assert code_anchors.render([{"path": f"m{i}.py"} for i in range(10)]).hidden == 2
    masked = code_anchors.render([{"path": "src/" + GH + ".py", "commit": "abcdef0", "symbol": KEY, "line": 3}])
    assert masked.anchors == [{"path": "src/[secret:github_token].py", "symbol": "api_key=[secret:credential_assignment]",
                               "line": 3, "commit": "abcdef0"}] and masked.hidden == 0
    assert code_anchors.render(masked.anchors).hidden == 1                         # a mask never validates as a path
