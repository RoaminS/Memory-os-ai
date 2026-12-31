"""4.4.0 (chantier 3, D10, arbitrages S1, S4, S8, S9): the write guard seen from outside the server.

- the Claude Code ``stop-nudge`` hook: a save whose result is a refusal (``"ok": false``, ``secret_detected``
  included) is not a save (S9); a save whose result is not in the transcript still counts, as before;
- ``v4/docs/SECRET_GUARD_v1.md``: every rule of the catalog, EXACTLY the placeholders of the code (S1), the refusal,
  the operator procedure for a ``blocked`` entry (S4) and the ``append`` limit (S8);
- the README states the guard once, in its security paragraph; the documents the selfcheck ingests, the guard doc,
  the README and SECURITY.md hold no finding of the guard.
Static reads (UTF-8, any OS) and in-process hook calls (no server, no network); portable, no engine.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from memory_os_v4 import secret_guard
from memory_os_v4.ops import hooks
from memory_os_v4.ops.settings import OpsSettings

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "v4" / "docs" / "SECRET_GUARD_v1.md"
SAVE = "mcp__memory-os-ai__memory_chat_save"
FACTS = "mcp__memory-os-ai__memory_add_facts"
GH = "gh" + "p_" + "Synth3ticTestValue0nly" + "AbCdEfGh12"
REFUSAL = {"ok": False, "code": "secret_detected", "outcome": "not_started", "retryable": False,
           "catalog": "secret-guard-v2", "findings": [{"field": "messages.0.content", "pattern": "github_token"}],
           "findings_truncated": False, "error": secret_guard._MESSAGES["secret_detected"]}


# ------------------------------------------------------------------------------------------- stop-nudge (S9)
def use(tool_id, name):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tool_id, "name": name}]}}


def result(tool_id, content, **extra):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tool_id, "content": content, **extra}]}}


def text(data):
    return [{"type": "text", "text": json.dumps(data)}]


def transcript(path: Path, entries) -> Path:
    path.write_text("".join((e if isinstance(e, str) else json.dumps(e)) + "\n" for e in entries), encoding="utf-8")
    return path


def test_a_refused_save_is_not_a_save(tmp_path):
    relayed = {**REFUSAL, "request_id": "r", "attempt_outcome": "not_sent", "mutation_sent": False,
               "automatic_retry": False}
    for refusal in (text(REFUSAL), json.dumps(REFUSAL), text(relayed),
                    text({"ok": False, "code": "maintenance_window", "outcome": "not_started"})):
        t = transcript(tmp_path / "t.jsonl", [use("1", "Bash"), use("2", SAVE), result("2", refusal),
                                              use("3", "Read"), use("4", "Edit")])
        assert hooks.count_tool_calls(t) == (4, 4), refusal


def test_an_accepted_save_and_a_save_without_result_still_reset_the_count(tmp_path):
    accepted = transcript(tmp_path / "a.jsonl", [use("1", "Bash"), use("2", FACTS),
                                                 result("2", text({"added": ["f1"], "ok": True})),
                                                 use("3", "Read"), use("4", "Edit")])
    assert hooks.count_tool_calls(accepted) == (4, 2)
    pending = transcript(tmp_path / "p.jsonl", [use("1", "Bash"), use("2", SAVE), use("3", "Read")])
    assert hooks.count_tool_calls(pending) == (3, 1)
    retried = transcript(tmp_path / "r.jsonl", [use("1", "Bash"), use("2", SAVE), result("2", text(REFUSAL)),
                                                use("3", SAVE), result("3", text({"episodes": 1})), use("4", "Read")])
    assert hooks.count_tool_calls(retried) == (4, 1)
    # A refusal of ANOTHER tool, or a result for an unknown id, changes nothing.
    other = transcript(tmp_path / "o.jsonl", [use("1", SAVE), use("2", "Bash"), result("2", text(REFUSAL)),
                                              result("9", text(REFUSAL)), use("3", "Read")])
    assert hooks.count_tool_calls(other) == (3, 2)


def test_odd_transcript_lines_never_break_the_count(tmp_path):
    t = transcript(tmp_path / "t.jsonl", [
        "not json", "[1, 2]", '{"type": "assistant", "message": "text"}', use("1", "Bash"), use("2", SAVE),
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": ["2"], "content": "x"}]}},
        result("2", [{"type": "text", "text": "not json"}, {"type": "image"}, "raw"]),
        {"type": "user", "isSidechain": True, "message": {"content": [
            {"type": "tool_result", "tool_use_id": "2", "content": text(REFUSAL)}]}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": ["x"], "name": None}]}},
        use("3", "Read"),
    ])
    assert hooks.count_tool_calls(t) == (4, 2)


def test_the_stop_nudge_asks_again_after_a_refused_save(tmp_path, monkeypatch):
    monkeypatch.setattr(hooks, "health_ok", lambda *a, **k: True)
    settings = OpsSettings(url="http://127.0.0.1:9/mcp/", token_file=tmp_path / "http.token",
                           store_dir=tmp_path / "store", backup_dir=tmp_path / "backup", backup_key=tmp_path / "key",
                           ops_dir=tmp_path / "ops", service_label=None)
    t = transcript(tmp_path / "t.jsonl", [use("1", "Bash"), use("2", "Bash"), use("3", SAVE),
                                          result("3", text(REFUSAL)), use("4", "Bash")])
    nudged = hooks.stop_nudge({"session_id": "s", "transcript_path": str(t)}, settings, threshold=3)
    assert nudged["decision"] == "block" and "4 tool calls" in nudged["reason"]
    saved = transcript(tmp_path / "u.jsonl", [use("1", "Bash"), use("2", "Bash"), use("3", SAVE),
                                              result("3", text({"episodes": 1})), use("4", "Bash")])
    assert hooks.stop_nudge({"session_id": "u", "transcript_path": str(saved)}, settings, threshold=3) is None


# ------------------------------------------------------------------------------------------------------ docs
def test_the_guard_doc_lists_every_rule_and_exactly_the_closed_placeholders():
    doc = DOC.read_text(encoding="utf-8")
    assert secret_guard.CATALOG_ID in doc
    table = re.findall(r"^\| `([a-z_]+)` \|", doc, flags=re.M)
    assert table == [rule.id for rule in secret_guard.DEFAULT.rules]
    section = doc[doc.index("### Placeholders"):doc.index("### Known blind spots")]
    listed = re.findall(r"^- `([^`]+)`", section, flags=re.M)
    assert listed[:2] == list(secret_guard._PLACEHOLDERS[:2])
    assert "`x{4,}` and `X{4,}`" in section and secret_guard._PLACEHOLDERS[2:] == ("x{4,}", "X{4,}")
    for refused in ("${VAR}", "%VAR%", "{{ var }}"):
        assert f"`{refused}`" in section
    for value in ("${VAR}", "%VAR%", "{{ var }}", "<lower>"):
        assert not secret_guard.is_placeholder(value), value


def test_the_guard_doc_states_the_refusal_the_s4_procedure_and_the_append_limit():
    doc = " ".join(DOC.read_text(encoding="utf-8").split())
    for phrase in ("**A refusal is definitive.**", '`attempt_outcome: "not_sent"`', "`secret_scan_failed`",
                   "`findings_truncated`", "never a file name, a line number, a value or a free key",
                   "this entry stays **`blocked`**", "`absence_is_not_nonexecution`", "a **new** `request_id`",
                   "(`unresolved_request`)", "Do not edit or delete a relay journal by hand",
                   "only the appended text is scanned", "`secret_scan_stale`", "is not counted as a save",
                   '`write_guards: {"secret_guard": "secret-guard-v2"}`'):
        assert phrase in doc, phrase


@pytest.mark.parametrize("name", ["v4/docs/SECRET_GUARD_v1.md", "v4/docs/ARCHITECTURE.md", "README.md",
                                  "SECURITY.md"])
def test_the_docs_hold_no_finding_of_the_guard(name):
    # ARCHITECTURE.md is the document the selfcheck ingests: a finding there would turn the selfcheck red.
    assert secret_guard.DEFAULT.scan_text((ROOT / name).read_text(encoding="utf-8")) == []


def test_the_readme_security_paragraph_states_the_write_guard_once():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme.count("(v4/docs/SECRET_GUARD_v1.md)") == 1 and DOC.is_file()
    start = readme.index("> **Security in ")
    paragraph = " ".join(line[1:].strip() for line in readme[start:].splitlines()
                         if line.startswith(">"))[:2000]
    sentence = paragraph[paragraph.index("From 4.4.0, credential-like content"):]
    end = "([write guard](v4/docs/SECRET_GUARD_v1.md))."
    sentence = sentence[:sentence.index(end) + len(end)]
    # Review of Lot 2: not "every write tool": memory_forget, memory_consolidate and memory_compact are outside.
    assert sentence == ("From 4.4.0, credential-like content (private keys, provider tokens, `password=…` assignments, "
                        "URLs with a password) is refused before any write, in the arguments of the write tools that "
                        "store caller text (all but `memory_forget`, `memory_consolidate` and `memory_compact`) and in "
                        "the files `memory_ingest` and `memory_migrate_v3` read, naming the field (or the file and "
                        "line) and the rule, never the value ([write guard](v4/docs/SECRET_GUARD_v1.md)).")
    from memory_os_v4.secret_guard import UNGUARDED_MUTATIONS
    assert UNGUARDED_MUTATIONS == {"memory_forget", "memory_consolidate", "memory_compact"}
    for name in ("README.md", "SECURITY.md"):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
        assert "no secret stored in memory by policy (from 4.4.0 enforced at write time: the write guard refuses " \
               "credential-like content before any write" in text, name
    assert paragraph.index("From 4.4.0") < paragraph.index("Quick links:")
