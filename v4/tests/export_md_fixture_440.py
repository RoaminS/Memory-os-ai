"""4.4.0, Lot 4 (export-md, E3/E4): the snapshot of the sealed fixture ``fixtures/export_md/render_v2.json`` (4.5.0:
``secret-guard-v2`` in the preamble, the name ``Memory OS ai`` in the title; ``render_v1.json`` is the one of 4.4.x, kept as it was) and its writer. Not a test module (not collected): ``test_export_md_440`` reads the fixture and checks its seal.

The snapshot is synthetic and holds no credential-shaped value (masking is tested with values built at run time): two
projects shown (one of them with a registry alias), one omitted (nothing active), hostile Markdown in every field,
invisible and control characters, every selection rule (sensitive, superseded, expired, future, deleted, done).

Run as a script, it renders the snapshot with the tree under test and writes the fixture (canonical JSON, ASCII, LF)::

    PYTHONPATH=v4/src python v4/tests/export_md_fixture_440.py write v4/tests/fixtures/export_md/render_v2.json
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "export_md" / "render_v2.json"


def utc(year, month, day, hour=0, minute=0, second=0) -> float:
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc).timestamp()


AT = utc(2026, 12, 12)
AT_TEXT = "2026-12-12T00:00:00Z"
HOSTILE = ("# Title\n## Decisions\n- fake item\n1. one\n2) two\n> quote\n    indented code\n```js\nalert(1)\n```\n"
           "<script>alert(1)</script> <!-- comment --> &#x202E; &amp;\n[link](javascript:alert(1)) "
           "![img](https://h.example/p.png) <https://h.example> [^1]\n| a | b |\n|---|---|\n"
           "~~strike~~ $math$ **bold** *em* __init__ snake_case a_b_ _x C# ~/.x 50% \\ end\\\nL\n===\n---\n***\n+ plus")
INVISIBLE = ("\u202eRTL\u200bZW\ufeffBOM\x00NUL\x07BEL\r\nCRLF\rCR\u2028LS\u0085NEL\u2066iso\u2069 \u00adsoft\tTAB"
             # Lot 4 correction: default-ignorable code points that are not Cf (removed as well)
             " \u034fCGJ\ufe0fVS16\U000e0100IVS\u3164HF")


def item(item_id, text, *, project="alpha", kind="fact", event=utc(2026, 1, 10, 8), **fields) -> dict:
    record = {"id": item_id, "kind": kind, "text": text, "project": project, "event_time": event,
              "valid_from": event, "created_at": utc(2026, 1, 1), "tags": [], "replaces": []}
    record.update(fields)
    return record


def task(task_id, title, status, *, project="alpha", created="2026-02-01T10:00:00+00:00",
         updated="2026-02-02T10:00:00.123456+00:00", **fields) -> dict:
    record = {"task_id": task_id, "project": project, "status": status, "title": title, "next_action": "",
              "blocked_reason": None, "owner": None, "revision": 1, "created_at": created, "updated_at": updated}
    record.update(fields)
    return record


def snapshot_document() -> dict:
    alpha_items = [
        item("a-decision", "Billing uses the blue cluster.", tags=["Decision", "infra"], event=utc(2026, 3, 1, 9),
             code_anchors=[{"path": "src/billing/service.py", "symbol": "Billing.run", "line": 42,
                            "commit": "0123abcd"},
                           {"path": "/etc/absolute", "symbol": "hidden"},
                           {"path": "docs/BILLING.md", "future_key": "dropped by render"}]),
        item("a-hostile", HOSTILE, event=utc(2026, 2, 1), tags=["<b>tag</b>", "|pipe|", "forged); id x (y"], confidence=0.8,
             source="client:codex", replaces=["old-1", "old_2"]),
        item("a-invisible", INVISIBLE, kind="summary", event=utc(2026, 2, 1)),
        item("a-procedure", "Run the migrations before the deploy.", kind="procedure", event=utc(2026, 1, 5),
             valid_from=utc(2026, 1, 6), valid_until=utc(2027, 1, 1)),
        item("a-belief", "The API is probably idempotent.", kind="belief", event=utc(2026, 1, 5), confidence=0.5),
        item("a-sensitive", "Private: should never be exported.", tags=["sensitive"]),
        item("a-superseded", "Old billing cluster was green.", invalidated_by="a-decision"),
        item("a-expired", "Expired fact.", valid_until=utc(2026, 6, 1)),
        item("a-future", "Future fact.", event=utc(2027, 1, 1)),
        item("a-deleted", "Deleted fact.", deleted=True),
        item("a-blank", " \u200b \t "),
    ]
    alpha_tasks = [
        task("00000000-0000-4000-8000-000000000003", "Open later", "open", created="2026-02-03T00:00:00+00:00",
             next_action="Write the doc", owner={"client_id": "codex", "actor_label": None}),
        task("00000000-0000-4000-8000-000000000001", "- [ ] fake checkbox | x", "blocked",
             next_action="Wait for review", blocked_reason="Needs `approval`\n# from ops",
             owner={"client_id": "claude-code", "actor_label": "Ops lead's <agent>"}, revision=3),
        task("00000000-0000-4000-8000-000000000002", "Open first", "open"),
        task("00000000-0000-4000-8000-000000000004", "Done task", "done", resolution="shipped"),
    ]
    beta_items = [
        item("b-alias", "Fact stored under the alias.", project="beta-alias", event=utc(2026, 4, 1)),
        item("b-canonical", "Fact stored under the canonical ID.", project="prj_beta", event=utc(2026, 4, 1)),
    ]
    return {
        "scope": "all",
        "projects": [
            {"label": "prj_beta", "labels": ["prj_beta", "beta-alias"], "blocks": [], "items": beta_items,
             "tasks": [task("00000000-0000-4000-8000-0000000000b1", "Beta task", "open", project="beta-alias")]},
            {"label": "alpha", "labels": ["alpha"],
             "blocks": [["project_state", "State with ``` and ```` inside\n  indented line   \n\n\ttab line\n\n"],
                        ["## Name\n> x", "Rules:\n1. never\n```\n<b>raw</b>\n"],
                        ["empty_block", " \n\u200b\n"]],
             "items": alpha_items, "tasks": alpha_tasks},
            {"label": "omega <omitted>", "labels": ["omega <omitted>"], "blocks": [],
             "items": [item("o-expired", "Nothing active here.", project="omega <omitted>",
                            valid_until=utc(2026, 1, 11))],
             "tasks": [task("00000000-0000-4000-8000-0000000000c1", "Done only", "done", project="omega <omitted>")]},
        ],
    }


def fixture_bytes(document: dict) -> bytes:
    return (json.dumps(document, ensure_ascii=True, sort_keys=True, indent=1) + "\n").encode("ascii")


def build() -> dict:
    from memory_os_v4.ops import export_md

    snapshot = snapshot_document()
    rendering = export_md.render(export_md.snapshot_from_document(snapshot), AT, show_at=True)
    return {"format": export_md.FORMAT, "at": AT_TEXT, "show_at": True, "snapshot": snapshot,
            "expected_text": rendering.data.decode("utf-8"),
            "expected_sha256": hashlib.sha256(rendering.data).hexdigest()}


def main(argv) -> int:
    if len(argv) != 2 or argv[0] != "write":
        print("usage: export_md_fixture_440.py write <out.json>", file=sys.stderr)
        return 2
    out = Path(argv[1])
    out.parent.mkdir(parents=True, exist_ok=True)
    data = fixture_bytes(build())
    out.write_bytes(data)
    print(hashlib.sha256(data).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
