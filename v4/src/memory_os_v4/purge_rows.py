"""4.5.0 (Lot 5): WHICH rows of a schema 8 store a physical purge removes or blanks, and how. No file, no policy here.

A selection is a set of rows, named one by one. A new purge computes it from the operator's target (``for_project``,
``for_items``); a registry entry names the same rows, VERSION by version, by salted digests, in any copy of the store
(``resolve``). What was written after the purge is never selected by it, and something that has a version the entry does
not name (an item, a task, a block, a document) is left whole, with the events and receipts that name it, and listed.

Ownership decides, never a word found in a text: rows of another project are not touched, whatever they contain; a
receipt is linked to an item by its scope and by the fields of its result that hold identifiers (``typed_references``).
``verify`` and ``verify_others`` check the result against the original database before anything is published.

Schema 8 is unchanged. The immutability triggers are dropped and created again, byte for byte, inside the transaction
that deletes the rows: no committed state exists without them.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import datetime as dt
from functools import lru_cache
import hashlib
import json
import re
import sqlite3
import unicodedata

from .opening import each
from .purge_registry import METADATA_KEY, NAMED, key_digest
from .sqlite_store import ACCESS_KEY, _json

ENGINE_SCOPE = "__engine_internal__"
ALL_SCOPES = ("*", json.dumps(["project", "*"]))
# A purged receipt keeps what makes an old request_id refused, and nothing computed from the request.
RECEIPT_KEPT = ("scope", "request_id", "operation", "state", "sequence", "committed_at", "explicit", "store_instance_id")
# The fields of the product's results and records that hold item identifiers: a string, or (nested) lists of strings.
_ITEM_FIELDS = frozenset({
    "id", "item_id", "summary_id", "target_id", "successor_id", "restore_id", "invalidated_by", "added", "deduped",
    "superseded", "forgotten", "deduped_pairs", "superseded_pairs", "member_ids", "chunk_ids", "parent_ids", "replaces"})
# Identifiers the product makes: the only ones looked for inside a longer text, and only to REPORT a citation.
_MADE_ID = re.compile(r"(?<![0-9a-zA-Z])(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|v3(?:ep|sum)-[0-9a-f]{24})"
                      r"(?![0-9a-zA-Z])")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# --------------------------------------------------------------------------------------------------- ownership
def project_scopes(label: str) -> set:
    """Every receipt scope of one project: the MCP tools' form and the facade's raw label."""
    return {label, json.dumps(["project", label])}


def scope_owner(scope: str, labels) -> str | None:
    """The project a receipt scope belongs to; None for the shared ones (every project, global, the engine, an operator).
    ``labels``: the labels of the store, which are the raw scopes of the facade."""
    if scope in (ENGINE_SCOPE, *ALL_SCOPES):
        return None
    try:
        kind, label = json.loads(scope)
    except (ValueError, TypeError):
        return scope if scope in labels else None
    return label if kind == "project" and isinstance(label, str) else None


def _tables(con) -> set:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def store_labels(con) -> set:
    tables = _tables(con)                        # an archive of schema 5 has no task nor event table
    found = {r[0] for r in con.execute("SELECT DISTINCT project FROM items")}
    found |= {json.loads(r[0])[0] for r in con.execute("SELECT DISTINCT block_key FROM block_versions")}
    if "task_versions" in tables:
        found |= {r[0] for r in con.execute("SELECT DISTINCT project FROM task_versions")}
    if "change_events" in tables:
        found |= {r[0][len("project:"):] for r in con.execute("SELECT DISTINCT project FROM change_events")
                  if r[0].startswith("project:")}
    for (raw,) in con.execute("SELECT value_json FROM store_metadata WHERE key='metadata'"):
        found |= set(json.loads(raw).get("last_consolidated_by_project") or {})
    return found - {None}


def typed_references(value, found=None) -> tuple[set, set]:
    """(item ids, task ids) a JSON value names in the fields made for them. Keys, texts and counts are never read."""
    items, tasks = found = found or (set(), set())
    if isinstance(value, dict):
        for key, inner in value.items():
            if key == "task_id" and isinstance(inner, str):
                tasks.add(inner)
            elif key == "ref" and value.get("type") == "item" and isinstance(inner, str):
                items.add(inner)
            elif key in _ITEM_FIELDS:
                _strings(inner, items, found)
            else:
                typed_references(inner, found)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            typed_references(inner, found)
    return found


def _strings(value, items, found):
    if isinstance(value, str):
        items.add(value)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            _strings(inner, items, found)
    elif isinstance(value, dict):
        typed_references(value, found)


def names(record, items: set, tasks: set) -> bool:
    """Does a kept record cite a purged item or task? For the report: typed fields, and the product's own identifiers
    inside a text."""
    cited_items, cited_tasks = typed_references(record)
    if cited_items & items or cited_tasks & tasks:
        return True
    return any(found in items or found in tasks for found in _MADE_ID.findall(_json(record)))


def blank_receipt(record_json: str, purge_id: str) -> str:
    """The purged form of a receipt (completed, or uncertain legacy): no result, no fingerprint, ``purged`` set.

    It stays a valid schema 8 receipt. Its empty fingerprint equals no request, so a release without the dedicated
    ``request_purged`` refusal (4.4.1) refuses the old ``request_id`` as a conflict; none replays nor re-inserts it."""
    record = json.loads(record_json)
    value = {**{k: record[k] for k in RECEIPT_KEPT if k in record}, "fingerprint": "", "purged": purge_id}
    if record.get("state") == "complete" and record.get("explicit", True):
        value["result"] = None
    return _json(value)


# --------------------------------------------------------------------------------------------------- selections
@dataclass
class Selection:
    """Rows, by their primary key in one database."""
    items: set = field(default_factory=set)
    tasks: set = field(default_factory=set)
    blocks: set = field(default_factory=set)            # block_versions.sequence
    events: set = field(default_factory=set)            # change_events.sequence, deleted
    events_redacted: set = field(default_factory=set)   # change_events.sequence, kept without its free text
    receipts: set = field(default_factory=set)          # request_receipts.sequence
    pending: set = field(default_factory=set)           # (scope, request_id) of legacy_pending_requests
    projects: set = field(default_factory=set)          # labels purged whole
    scopes: set = field(default_factory=set)            # receipt scopes of the project(s) concerned
    owners: set = field(default_factory=set)            # the project(s) this purge may touch
    legacy: bool = False
    changed: dict = field(default_factory=dict)         # ``resolve``: named, but changed since; kept

    @property
    def empty(self) -> bool:
        return not (self.items or self.tasks or self.blocks or self.events or self.events_redacted or self.receipts
                    or self.pending or self.legacy)

    def rows(self) -> tuple:
        return (self.items, self.tasks, self.blocks, self.events, self.events_redacted, self.receipts, self.pending,
                self.legacy)


def _select_receipts(con, selection: Selection) -> None:
    """Receipts of the projects concerned; with a shared scope, only those whose result names a purged row. Receipts
    without a replay value (implicit ones) lose their fingerprint with the project's and the shared ones."""
    labels = store_labels(con) | selection.owners
    for sequence, scope, raw in con.execute("SELECT sequence,scope,record_json FROM request_receipts"):
        receipt = json.loads(raw)
        owner = scope_owner(scope, labels)
        if "purged" in receipt or (owner is not None and owner not in selection.owners):
            continue
        if not receipt.get("explicit", True):
            chosen = owner is not None or scope in (ENGINE_SCOPE, *ALL_SCOPES)
        elif owner is not None and owner in selection.projects:
            chosen = True
        else:
            items, tasks = typed_references(receipt.get("result"))
            chosen = bool(items & selection.items or tasks & selection.tasks)
        if chosen:
            selection.receipts.add(sequence)
    for scope, request_id, raw in con.execute("SELECT scope,request_id,record_json FROM legacy_pending_requests"):
        owner = scope_owner(scope, labels)
        if "purged" not in json.loads(raw) and owner is not None and owner in selection.owners:
            selection.pending.add((scope, request_id))


def for_project(con, labels) -> Selection:
    labels = set(labels)
    marks, args = ",".join("?" for _ in labels), sorted(labels)
    selection = Selection(
        items={r[0] for r in con.execute(f"SELECT id FROM items WHERE project IN ({marks})", args)},  # noqa: S608 - only ``?`` marks are built
        tasks={r[0] for r in con.execute(f"SELECT DISTINCT task_id FROM task_versions WHERE project IN ({marks})", args)},  # noqa: S608 - only ``?`` marks are built
        blocks={s for s, key in con.execute("SELECT sequence,block_key FROM block_versions") if json.loads(key)[0] in labels},
        events={r[0] for r in con.execute(f"SELECT sequence FROM change_events WHERE project IN ({marks})",  # noqa: S608 - only ``?`` marks are built
                                          ["project:" + label for label in args])},
        projects=labels, owners=labels, scopes=set().union(*(project_scopes(label) for label in labels)))
    _select_receipts(con, selection)
    selection.legacy = legacy_holds(con, selection)
    return selection


def event_names(event: dict, items: set) -> bool:
    return (any(r.get("id") in items and r.get("kind") not in {"block", "task"} for r in event.get("refs") or [])
            or any({i.get("target_id"), i.get("successor_id")} & items for i in event.get("impacts") or []))


def for_items(con, ids, project: str) -> Selection:
    selection = Selection(items=set(ids), owners={project}, scopes=project_scopes(project))
    for sequence, raw in con.execute("SELECT sequence,record_json FROM change_events WHERE project=?", ("project:" + project,)):
        if event_names(json.loads(raw), selection.items):
            selection.events_redacted.add(sequence)
    _select_receipts(con, selection)
    selection.legacy = legacy_holds(con, selection)
    return selection


# What identifies each VERSION for good: never its text. An identifier, a revision or a sequence number may be used again
# in another copy: the time of writing (or the random event id) tells the two rows apart.
def _identities(con) -> dict:
    tables = _tables(con)
    found = {"items": {}, "tasks": {}, "blocks": {}, "events": {}, "receipts": {}, "pending": {}}
    for item_id, revision, recorded in con.execute("SELECT item_id,revision,recorded_at FROM item_versions"):
        found["items"][(item_id, revision)] = [item_id, revision, recorded]
    for sequence, key, updated in con.execute("SELECT sequence,block_key,json_extract(record_json,'$.updated_at') "
                                              "FROM block_versions"):
        found["blocks"][(key, sequence)] = [sequence, key, updated]
    if "task_versions" in tables:
        for task_id, revision, updated in con.execute(
                "SELECT task_id,revision,json_extract(record_json,'$.updated_at') FROM task_versions"):
            found["tasks"][(task_id, revision)] = [task_id, revision, updated]
    if "change_events" in tables:
        for sequence, event_id in con.execute("SELECT sequence,event_id FROM change_events"):
            found["events"][sequence] = [sequence, event_id]
    for sequence, scope, request_id, raw in con.execute("SELECT sequence,scope,request_id,record_json FROM request_receipts"):
        record = json.loads(raw)
        if "purged" not in record:
            found["receipts"][sequence] = [sequence, scope, request_id, record.get("committed_at")]
    for scope, request_id, raw in con.execute("SELECT scope,request_id,record_json FROM legacy_pending_requests"):
        if "purged" not in json.loads(raw):
            found["pending"][(scope, request_id)] = [scope, request_id]
    return found


def entry_names(con, selection: Selection) -> dict:
    """What a registry entry will name: the identity of every selected row, each version of its own."""
    rows = _identities(con)
    return {"items": [v for (i, _), v in rows["items"].items() if i in selection.items],
            "tasks": [v for (i, _), v in rows["tasks"].items() if i in selection.tasks],
            "blocks": [v for (_, s), v in rows["blocks"].items() if s in selection.blocks],
            "events": [rows["events"][i] for i in selection.events],
            "events_redacted": [rows["events"][i] for i in selection.events_redacted],
            "receipts": [rows["receipts"][i] for i in selection.receipts],
            "pending": [rows["pending"][i] for i in selection.pending],
            "projects": selection.projects, "scopes": selection.scopes}


def _whole(versions, named) -> tuple[set, set]:
    """(things whose every version is named, things named in part only). ``versions``: (thing, version) keys."""
    seen, unnamed = set(), set()
    for version in versions:
        (seen if version in named else unnamed).add(version[0])
    return seen - unnamed, seen & unnamed


def _documents(con, labels) -> dict:
    """(project, document) -> the items of its chunks, in the projects purged whole."""
    found = {}
    if labels:
        for item_id, project, raw in con.execute(
                "SELECT i.id,i.project,v.record_json FROM items i JOIN item_versions v ON v.item_id=i.id AND "
                "v.revision=i.current_revision WHERE i.kind='doc'"):
            reference = json.loads(raw).get("doc_ref")
            if project in labels and reference:
                found.setdefault((project, reference), set()).add(item_id)
    return found


def resolve(con, entry: dict, *, archive: bool = False) -> Selection:
    """The rows a registry entry names in this database, version by version, and no other.

    ``archive``: an encrypted archive older than the purge, as the recovery proved it. What its authority had already
    dropped by itself before the purge (old change events, receipts without a replay value) could not be named: it is
    taken by its project label or scope. The recovery starts a new change journal anyway."""
    salt, rows = entry["salt"], _identities(con)

    def named(name, kind, candidates):
        wanted = set(entry[name])
        return {key for key, identity in candidates.items() if key_digest(salt, kind, identity) in wanted} if wanted else set()

    labels = store_labels(con)
    scopes = {r[0] for r in con.execute("SELECT DISTINCT scope FROM request_receipts "
                                        "UNION SELECT scope FROM legacy_pending_requests")}
    projects = named("projects", "project", {v: v for v in labels})
    items, items_changed = _whole(rows["items"], named("items", "item version", rows["items"]))
    tasks, tasks_changed = _whole(rows["tasks"], named("tasks", "task version", rows["tasks"]))
    keys, keys_changed = _whole(rows["blocks"], named("blocks", "block version", rows["blocks"]))
    for chunks in _documents(con, projects).values():
        if chunks - items and chunks & (items | items_changed):      # the document has a chunk written or changed since
            items_changed |= chunks & items
            items -= chunks
    events = named("events", "event", rows["events"])
    redacted = named("events_redacted", "event_redacted", rows["events"])
    receipts = named("receipts", "receipt", rows["receipts"])
    held_events, held_receipts = set(), set()
    if items_changed or tasks_changed or keys_changed:
        block_names = {f"block:{json.loads(key)[1]}" for key in keys_changed}
        for sequence, raw in con.execute("SELECT sequence,record_json FROM change_events") if events | redacted else ():
            event = json.loads(raw)
            if sequence in events | redacted and (event_names(event, items_changed) or any(
                    (r.get("kind") == "task" and r.get("id") in tasks_changed)
                    or (r.get("kind") == "block" and r.get("id") in block_names) for r in event.get("refs") or [])):
                held_events.add(sequence)
        for sequence, raw in con.execute("SELECT sequence,record_json FROM request_receipts"):
            if sequence in receipts:
                cited_items, cited_tasks = typed_references(json.loads(raw).get("result"))
                if cited_items & items_changed or cited_tasks & tasks_changed:
                    held_receipts.add(sequence)
    selection = Selection(
        items=items, tasks=tasks, blocks={s for key, s in rows["blocks"] if key in keys},
        events=events - held_events, events_redacted=_still_to_redact(con, entry, redacted - held_events),
        receipts=receipts - held_receipts, pending=named("pending", "pending", rows["pending"]),
        projects=projects, scopes=named("scopes", "scope", {v: v for v in scopes}),
        legacy=entry["legacy_removed"] and bool(con.execute("SELECT 1 FROM legacy_files LIMIT 1").fetchone()
                                                or con.execute("SELECT 1 FROM legacy_request_log LIMIT 1").fetchone()),
        changed={"items": items_changed, "tasks": tasks_changed, "blocks": keys_changed, "events": held_events,
                 "receipts": held_receipts})
    selection.owners = projects | {p for i, p in con.execute("SELECT id,project FROM items") if i in items}
    if archive:
        if "change_events" in _tables(con):
            selection.events |= {s for s, label in con.execute("SELECT sequence,project FROM change_events")
                                 if label.startswith("project:") and label[len("project:"):] in projects}
        shared = {ENGINE_SCOPE, *ALL_SCOPES}
        for sequence, scope, raw in con.execute("SELECT sequence,scope,record_json FROM request_receipts"):
            record = json.loads(raw)
            if "purged" not in record and not record.get("explicit", True) and (scope in selection.scopes or scope in shared):
                selection.receipts.add(sequence)
    return selection


def still_holds(con, entry: dict) -> bool:
    """Does this database hold anything an entry names (one version is enough, whatever was written since)? An event that
    was only redacted stays, without content: it does not count."""
    salt, rows = entry["salt"], _identities(con)
    for name in ("items", "tasks", "blocks", "events", "receipts", "pending"):
        wanted = set(entry[name])
        if wanted and any(key_digest(salt, NAMED[name], identity) in wanted for identity in each(rows[name].values())):
            return True
    return entry["legacy_removed"] and con.execute("SELECT 1 FROM legacy_files LIMIT 1").fetchone() is not None


def _still_to_redact(con, entry, sequences) -> set:
    return {s for s, raw in con.execute("SELECT sequence,record_json FROM change_events") if s in sequences
            and entry["purge_id"] not in json.loads(raw).get("purged", [])} if sequences else set()


def without_kept(selection: Selection, archive, authority) -> Selection:
    """For the recovery: the rows a purge names that the authority STILL holds, unchanged since the archive (they had been
    changed when ``--resume`` ran there, so they were kept). The authority decides: they stay in the copy too."""
    present = {table: set(authority.execute(f"SELECT {columns} FROM {table}")) for table, columns in (  # noqa: S608 - table and column names of the tuple below
        ("item_versions", "item_id,revision,record_sha256"), ("task_versions", "task_id,revision,record_sha256"),
        ("block_versions", "sequence,block_key,record_sha256"), ("change_events", "sequence,event_id,record_sha256"),
        ("request_receipts", "sequence,request_id,record_sha256"))}

    def kept(table, columns):
        try:
            return {r[0] for r in archive.execute(f"SELECT {columns} FROM {table}") if r in present[table]}  # noqa: S608 - table and column names of the tuple above
        except sqlite3.OperationalError:         # an archive older than this table
            return set()
    selection.items -= kept("item_versions", "item_id,revision,record_sha256")
    selection.tasks -= kept("task_versions", "task_id,revision,record_sha256")
    selection.blocks -= kept("block_versions", "sequence,block_key,record_sha256")
    events = kept("change_events", "sequence,event_id,record_sha256")
    selection.events -= events
    selection.events_redacted -= events
    selection.receipts -= kept("request_receipts", "sequence,request_id,record_sha256")
    return selection


def kept_by_resume(con, entries) -> dict:
    """What ``--resume`` leaves: things a purge names that have changed since, whole; and, in the projects purged, what no
    purge names (written since, or already gone from the store when it was purged: old change events)."""
    known, names_ = store_labels(con), ("items", "tasks", "blocks", "events", "receipts")
    explicit = {r[0]: scope_owner(r[1], known) for r in con.execute("SELECT sequence,scope,record_json FROM request_receipts")
                if json.loads(r[2]).get("explicit", True) and "purged" not in json.loads(r[2])}
    owner = {"items": dict(con.execute("SELECT id,project FROM items")),
             "tasks": dict(con.execute("SELECT DISTINCT task_id,project FROM task_versions")),
             "blocks": {k: json.loads(k)[0] for (k,) in con.execute("SELECT DISTINCT block_key FROM block_versions")},
             "events": {s: p[len("project:"):] for s, p in con.execute("SELECT sequence,project FROM change_events")
                        if p != "global"},
             "receipts": explicit}
    keys = {s: key for s, key in con.execute("SELECT sequence,block_key FROM block_versions")}
    labels, taken = set(), {name: set() for name in names_}
    changed = {name: set() for name in names_}
    for entry in entries:
        selection = resolve(con, entry)
        labels |= selection.projects
        for name in names_:
            taken[name] |= {keys[s] for s in selection.blocks} if name == "blocks" else getattr(selection, name)
            changed[name] |= selection.changed[name]
    kept = {name: changed[name] | {k for k, label in owner[name].items() if label in labels and k not in taken[name]}
            for name in names_}
    return {"kept": {**{name: sorted(kept[name]) for name in names_}, "project_labels": sorted(labels)},
            "changed": {name: sorted(changed[name]) for name in names_}}


# --------------------------------------------------------------------------------- the archive of a migration
def legacy_holds(con, selection) -> bool:
    """Do the archived JSONL files of a migration hold the selection? They mix every project in one file, with the
    derived indexes and vectors next to it: they are then removed whole. Records are read, whole labels and identifiers
    compared; a record without a project belonged to ``default``."""
    labels, ids = selection.projects, selection.items
    wanted = labels | ids | (selection.scopes if labels else set())

    def leaf(value) -> bool:
        if isinstance(value, str):
            return value in wanted
        if isinstance(value, dict):
            return any(leaf(k) or leaf(v) for k, v in value.items())
        return isinstance(value, list) and any(leaf(v) for v in value)

    def record_holds(name, record) -> bool:
        if name == "items.jsonl":
            return record.get("id") in ids or record.get("project", "default") in labels
        if name == "blocks.jsonl":
            return record.get("scope", "project") == "project" and record.get("project", "default") in labels
        if name == "requests.jsonl":
            return record.get("scope") in (selection.scopes if labels else ()) or bool(
                typed_references(record.get("result"))[0] & ids)
        return leaf(record)                     # repair traces, maps, metadata: any whole string

    for path, contents in con.execute("SELECT path,contents FROM legacy_files"):
        try:
            text = bytes(contents).decode("utf-8")
            records = [json.loads(line) for line in text.splitlines() if line.strip()] if path.endswith(".jsonl") else (
                [json.loads(text)] if path.endswith(".json") else [])
        except ValueError:
            records = [""] if path.endswith(".npy") else [v for v in wanted if v.encode("utf-8", "surrogatepass") in bytes(contents)]
        if any(record_holds(path, r) if isinstance(r, dict) else leaf(r) for r in records):
            return True
    return any(record_holds("requests.jsonl", json.loads(raw))
               for (raw,) in con.execute("SELECT record_json FROM legacy_request_log"))


# --------------------------------------------------------------------------------------------------- the changes
@dataclass
class Changes:
    """Every row a purge touches, computed before anything is written (the preview reads it too)."""
    item_versions: int = 0
    task_versions: int = 0
    block_keys: int = 0
    events: dict = field(default_factory=dict)                 # sequence -> redacted record
    receipts: dict = field(default_factory=dict)               # sequence -> blanked record
    explicit_receipts: int = 0
    shared_receipts: list = field(default_factory=list)        # explicit receipts of no single project, blanked
    pending: dict = field(default_factory=dict)                # (scope, request_id) -> blanked record
    metadata: dict = field(default_factory=dict)               # key -> new value
    metadata_deleted: set = field(default_factory=set)         # 4.5.0 (Lot 3): access counts of the purged items
    vectors: int = 0
    legacy_files: int = 0
    legacy_requests: int = 0

    def counts(self, selection) -> dict:
        return {"items": len(selection.items), "item_versions": self.item_versions, "tasks": len(selection.tasks),
                "task_versions": self.task_versions, "blocks": self.block_keys,
                "block_versions": len(selection.blocks), "change_events_deleted": len(selection.events),
                "change_events_redacted": len(self.events), "receipts_blanked": len(self.receipts),
                "receipts_blanked_explicit": self.explicit_receipts,
                "receipts_blanked_of_no_single_project": len(self.shared_receipts),
                "legacy_uncertain_receipts_blanked": len(self.pending), "embedding_cache_vectors": self.vectors,
                "legacy_files": self.legacy_files, "legacy_request_log": self.legacy_requests,
                "metadata_records": len(self.metadata), "access_counts_deleted": len(self.metadata_deleted)}


def _redacted_event(event: dict, items: set, purge_id: str) -> dict:
    """An event of something kept that also names what is purged: the other references stay, the free text goes."""
    return {**event, "reason": None, "audit_ids": [], "purged": [*event.get("purged", []), purge_id],
            "refs": [r for r in event.get("refs") or [] if r.get("id") not in items or r.get("kind") in {"block", "task"}],
            "impacts": [i for i in event.get("impacts") or []
                        if not {i.get("target_id"), i.get("successor_id")} & items]}


def plan(con, selection: Selection, purge_id: str) -> Changes:
    changes, labels = Changes(), store_labels(con) | selection.owners
    changes.item_versions = sum(1 for (i,) in con.execute("SELECT item_id FROM item_versions") if i in selection.items)
    changes.task_versions = sum(1 for (i,) in con.execute("SELECT task_id FROM task_versions") if i in selection.tasks)
    changes.block_keys = len({key for s, key in con.execute("SELECT sequence,block_key FROM block_versions")
                              if s in selection.blocks})
    for sequence, raw in con.execute("SELECT sequence,record_json FROM change_events"):
        if sequence in selection.events_redacted and sequence not in selection.events:
            changes.events[sequence] = _json(_redacted_event(json.loads(raw), selection.items, purge_id))
    for sequence, scope, raw in con.execute("SELECT sequence,scope,record_json FROM request_receipts ORDER BY sequence"):
        if sequence in selection.receipts:
            changes.receipts[sequence] = blank_receipt(raw, purge_id)
            if json.loads(raw).get("explicit", True):
                changes.explicit_receipts += 1
                if scope_owner(scope, labels) is None:
                    changes.shared_receipts.append(sequence)
    for scope, request_id, raw in con.execute("SELECT scope,request_id,record_json FROM legacy_pending_requests"):
        if (scope, request_id) in selection.pending:
            changes.pending[(scope, request_id)] = blank_receipt(raw, purge_id)
    metadata = {key: json.loads(raw) for key, raw in con.execute("SELECT key,value_json FROM store_metadata")}
    meta = metadata.get("metadata") or {}
    new, emptied = dict(meta), selection.projects - _owners_left(con, selection)
    if emptied & set(meta.get("last_consolidated_by_project") or {}):
        new["last_consolidated_by_project"] = {k: v for k, v in meta["last_consolidated_by_project"].items()
                                               if k not in emptied}
    if meta.get("recovery_history"):
        new["recovery_history"] = [{**event, "forgets_replayed": [
            r for r in event["forgets_replayed"]
            if r.get("item_id") not in selection.items and r.get("project") not in emptied]}
            if isinstance(event, dict) and event.get("forgets_replayed") else event for event in meta["recovery_history"]]
    if new != meta:
        changes.metadata["metadata"] = new
    chunks = metadata.get("chunk_map") or {}
    kept = {k: v for k, v in chunks.items() if k not in selection.items and v not in selection.items}
    if kept != chunks:
        changes.metadata["chunk_map"] = kept
    # 4.5.0 (Lot 3): the access count of an item goes with it (its id is in the key), as does a count left by an item that
    # no longer exists: an item created again under that id starts from nothing.
    left = {i for (i,) in con.execute("SELECT id FROM items")} - selection.items
    changes.metadata_deleted = {key for key in metadata if key.startswith(ACCESS_KEY) and key[len(ACCESS_KEY):] not in left}
    changes.vectors = con.execute("SELECT count(*) FROM embedding_cache").fetchone()[0]
    if selection.legacy:
        changes.legacy_files = con.execute("SELECT count(*) FROM legacy_files").fetchone()[0]
        changes.legacy_requests = con.execute("SELECT count(*) FROM legacy_request_log").fetchone()[0]
    return changes


def _owners_left(con, selection) -> set:
    """Projects that still own something once the selection is gone (written after the purge being resumed)."""
    return ({p for i, p in con.execute("SELECT id,project FROM items") if i not in selection.items}
            | {p for i, p in con.execute("SELECT task_id,project FROM task_versions") if i not in selection.tasks}
            | {json.loads(k)[0] for s, k in con.execute("SELECT sequence,block_key FROM block_versions")
               if s not in selection.blocks})


def _schema(con):
    return con.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
                       "ORDER BY type,name").fetchall()


def execute(store, selection: Selection, changes: Changes) -> None:
    """Inside ``store.transaction()``: drop the triggers, erase, create them again identically. Every write passes the
    store's injectable boundary (``SQLiteStore.write``)."""
    con = store._connection
    if not con.in_transaction:
        raise RuntimeError("A purge runs inside one store transaction")
    if con.execute("PRAGMA secure_delete").fetchone()[0] != 1:
        raise RuntimeError("secure_delete must be ON before a purge")
    before = _schema(con)
    triggers = [(name, sql) for kind, name, _, sql in before if kind == "trigger"]
    for name, _ in triggers:
        store.write("purge_drop_trigger", f'DROP TRIGGER "{name}"')
    for item_id in sorted(selection.items):
        store.write("purge_item", "DELETE FROM items WHERE id=?", (item_id,))
        store.write("purge_item_versions", "DELETE FROM item_versions WHERE item_id=?", (item_id,))
    for task_id in sorted(selection.tasks):
        for table in ("task_lookup", "task_current", "task_versions"):
            store.write("purge_task", f"DELETE FROM {table} WHERE task_id=?", (task_id,))  # noqa: S608 - table names of the tuple above
    for sequence in sorted(selection.blocks):
        store.write("purge_block", "DELETE FROM block_versions WHERE sequence=?", (sequence,))
    for sequence in sorted(selection.events):
        store.write("purge_event", "DELETE FROM change_events WHERE sequence=?", (sequence,))
    for sequence, record in changes.events.items():
        store.write("purge_event", "UPDATE change_events SET record_json=?,record_sha256=? WHERE sequence=?",
                    (record, _sha(record), sequence))
    for sequence, record in changes.receipts.items():
        store.write("purge_receipt", "UPDATE request_receipts SET record_json=?,record_sha256=? WHERE sequence=?",
                    (record, _sha(record), sequence))
    for (scope, request_id), record in changes.pending.items():
        store.write("purge_receipt", "UPDATE legacy_pending_requests SET record_json=?,record_sha256=? "
                    "WHERE scope=? AND request_id=?", (record, _sha(record), scope, request_id))
    for key, value in changes.metadata.items():
        store.write("purge_metadata", "UPDATE store_metadata SET value_json=? WHERE key=?", (_json(value), key))
    for key in sorted(changes.metadata_deleted):
        store.write("purge_metadata", "DELETE FROM store_metadata WHERE key=?", (key,))
    store.write("purge_vectors", "DELETE FROM embedding_cache")
    if selection.legacy:
        store.write("purge_legacy", "DELETE FROM legacy_files")
        store.write("purge_legacy", "DELETE FROM legacy_request_log")
    for _, sql in triggers:
        store.write("purge_create_trigger", sql)
    if _schema(con) != before:
        raise RuntimeError("Schema 8 was not restored identically; the purge is rolled back")


def record_commitment(store, commitment: dict) -> None:
    store.write("purge_commitment", "INSERT INTO store_metadata VALUES(?,?) ON CONFLICT(key) DO UPDATE "
                "SET value_json=excluded.value_json", (METADATA_KEY, _json(commitment)))


class Admission:
    """Which rows of an OLDER copy may be missing from, or blanked in, the current authority: only those the registry
    entries newer than that copy name in it. Everything else keeps the strict rule of the recovery."""

    def __init__(self, archive, entries):
        self._named = [(entry, resolve(archive, entry)) for entry in entries]

    def admits(self, table: str, row, current) -> bool:
        if table in {"legacy_files", "legacy_request_log"}:
            return current is None and any(entry["legacy_removed"] for entry, _ in self._named)
        for entry, selection in self._named:
            if ((table == "item_versions" and row[0] in selection.items)
                    or (table == "task_versions" and row[0] in selection.tasks)
                    or (table == "block_versions" and row[0] in selection.blocks)):
                return True
            if (table == "request_receipts" and row[0] in selection.receipts) or (
                    table == "legacy_pending_requests" and (row[0], row[1]) in selection.pending):
                record = blank_receipt(row[-2], entry["purge_id"])
                if current is not None and tuple(current) == (*row[:-2], record, _sha(record)):
                    return True
        return False


# --------------------------------------------------------------------------------------------------- the checks
def _digest(row) -> bytes:
    return hashlib.sha256(_json([hashlib.sha256(v).hexdigest() if isinstance(v, bytes) else v for v in row]).encode()).digest()


_TABLES = ("items", "item_versions", "task_versions", "task_current", "task_lookup", "block_versions", "change_events",
           "request_receipts", "legacy_pending_requests", "legacy_files", "legacy_request_log", "schema_migrations")


def verify(before, after, selection: Selection, changes: Changes, *, receipts_added: int) -> None:
    """Table by table, what is left is EXACTLY the previous rows minus the selection, with the planned rewrites and
    nothing else. Raises before anything is published."""
    for table in _TABLES:
        wanted, found = Counter(), Counter(_digest(row) for row in after.execute(f'SELECT * FROM "{table}"'))  # noqa: S608 - table names of ``_TABLES``
        for row in before.execute(f'SELECT * FROM "{table}"'):  # noqa: S608 - table names of ``_TABLES``
            key, record = row[0], None
            if ((table in {"items", "item_versions"} and key in selection.items)
                    or (table.startswith("task_") and key in selection.tasks)
                    or (table == "block_versions" and key in selection.blocks)
                    or (table == "change_events" and key in selection.events)
                    or (table in {"legacy_files", "legacy_request_log"} and selection.legacy)):
                continue
            at = len(row) - 2
            if table == "change_events":
                record, at = changes.events.get(key), 4
            elif table == "request_receipts":
                record = changes.receipts.get(key)
            elif table == "legacy_pending_requests":
                record = changes.pending.get((row[0], row[1]))
            if record is not None:
                row = (*row[:at], record, _sha(record), *row[at + 2:])
            wanted[_digest(row)] += 1
        extra = receipts_added if table == "request_receipts" else 0
        if wanted - found or sum((found - wanted).values()) != extra:
            raise RuntimeError(f"Purge verification failed on {table}: other records would change; nothing published")
    if after.execute("SELECT count(*) FROM embedding_cache").fetchone()[0]:
        raise RuntimeError("Purge verification failed: the vector cache is not empty; nothing published")
    old, new = ({k: json.loads(v) for k, v in con.execute("SELECT key,value_json FROM store_metadata")
                 if k != METADATA_KEY} for con in (before, after))
    if {**{k: v for k, v in old.items() if k not in changes.metadata_deleted}, **changes.metadata} != new:
        raise RuntimeError("Purge verification failed on store_metadata: other records would change; nothing published")
    verify_others(before, after, selection.owners, changes.shared_receipts)


def verify_others(before, after, owners: set, announced) -> None:
    """Independent of the plan: from the two databases alone, every row that belongs to another project, or to none, is
    the same. The exceptions are the shared receipts the report announced and the shared receipts without a result."""
    labels = store_labels(before) | store_labels(after) | owners
    announced = set(announced)
    block = "SELECT * FROM block_versions"
    owned = {
        "items": ("SELECT * FROM items", lambda r: r[1]),
        "item_versions": ("SELECT * FROM item_versions", lambda r: json.loads(r[2])["project"]),
        "task_versions": ("SELECT * FROM task_versions", lambda r: r[2]),
        "task_lookup": ("SELECT * FROM task_lookup", lambda r: r[2]),
        "block_versions": (block, lambda r: json.loads(r[1])[0]),
        "change_events": ("SELECT * FROM change_events", lambda r: r[3][len("project:"):] if r[3] != "global" else None),
        "request_receipts": ("SELECT * FROM request_receipts", lambda r: scope_owner(r[1], labels)),
        "legacy_pending_requests": ("SELECT * FROM legacy_pending_requests", lambda r: scope_owner(r[0], labels))}

    def others(con, table):
        sql, owner = owned[table]
        for row in con.execute(sql):
            if owner(row) in owners:
                continue
            if table == "request_receipts" and (row[0] in announced or row[1] == "operator:purge" or (
                    owner(row) is None and not json.loads(row[3]).get("explicit", True))):
                continue
            yield _digest(row)
    for table in owned:
        if Counter(others(before, table)) != Counter(others(after, table)):
            raise RuntimeError(f"Purge verification failed: rows of another project would change in {table}; nothing published")


# ------------------------------------------------------------------------------------------- what the store keeps
def normalized(text: str) -> str:
    """As ``store.text_hash`` reads a text: no accents, no case, single spaces."""
    text = unicodedata.normalize("NFKD", text.lower())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def _leaves(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for inner in value.values():
            yield from _leaves(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _leaves(inner)


SHORTEST = 4        # letters: a shorter text would match everything
_WORD = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]|[^\W\u3040-\u30ff\u3400-\u9fff]+")     # a word, or one CJK character
_PRIME, _BASE = (1 << 61) - 1, 1_000_003
_WINDOW = 8


@lru_cache(maxsize=None)
def _power(length: int) -> int:
    return pow(_BASE, length, _PRIME)


class TextIndex:
    """Whole texts, found inside other texts in linear time: fingerprints of runs of words, in memory only.

    Each text is the sequence of its words (no case, accents, spacing nor punctuation). A text of up to ``_WINDOW`` words is
    looked for as such; a longer one by its first ``_WINDOW`` words, then by its full length, both read from one table
    of prefix fingerprints per document: never a comparison of every text with every document."""

    def __init__(self):
        self.short, self.long, self.steps = {}, {}, 0

    @staticmethod
    def words(text: str) -> list:
        return _WORD.findall(unicodedata.normalize("NFC", normalized(text)))

    @staticmethod
    def _prefixes(words) -> list:
        table = [0]
        for word in words:
            table.append((table[-1] * _BASE + hash(word) % _PRIME) % _PRIME)
        return table

    @staticmethod
    def _run(table, start, length) -> int:
        return (table[start + length] - table[start] * _power(length)) % _PRIME

    def add(self, text: str) -> bool:
        words = self.words(text)
        if sum(map(len, words)) < SHORTEST:
            return not words
        table = self._prefixes(words)
        if len(words) <= _WINDOW:
            self.short.setdefault(len(words), set()).add(table[-1])
        else:
            self.long.setdefault(self._run(table, 0, _WINDOW), {}).setdefault(len(words), set()).add(table[-1])
        return True

    def found_in(self, texts) -> bool:
        words = []
        for text in texts:
            words += [*self.words(text), "\n"]      # never across two fields
        table = self._prefixes(words)
        for start in range(len(words)):
            for length, runs in self.short.items():
                self.steps += 1
                if start + length <= len(words) and self._run(table, start, length) in runs:
                    return True
            if self.long and start + _WINDOW <= len(words):
                self.steps += 1
                for length, runs in self.long.get(self._run(table, start, _WINDOW), {}).items():
                    self.steps += 1
                    if start + length <= len(words) and self._run(table, start, length) in runs:
                        return True
        return False


def same_text(con, selection: Selection, index=None) -> tuple[set, int]:
    """(kept records that contain the whole text of a purged item, block or task title; purged texts too short to look
    for). Case, accents, spacing and punctuation are ignored; an extract or a rewording is not found."""
    index, short = index or TextIndex(), 0
    for sql, gone, name in (("SELECT item_id,record_json FROM item_versions", selection.items, "text"),
                            ("SELECT task_id,record_json FROM task_versions", selection.tasks, "title"),
                            ("SELECT sequence,record_json FROM block_versions", selection.blocks, "text")):
        for key, raw in con.execute(sql):
            if key in gone and not index.add(json.loads(raw)[name]):
                short += 1
    found = set()
    if index.short or index.long:
        for kind, sql, gone in (
                ("item", "SELECT item_id,record_json FROM item_versions", selection.items),
                ("task", "SELECT task_id,record_json FROM task_versions", selection.tasks),
                ("block", "SELECT sequence,record_json FROM block_versions", selection.blocks),
                ("event", "SELECT sequence,record_json FROM change_events", selection.events | selection.events_redacted),
                ("receipt", "SELECT sequence,record_json FROM request_receipts", selection.receipts),
                ("metadata", "SELECT key,value_json FROM store_metadata WHERE key='metadata'", ())):
            for key, raw in con.execute(sql):
                if key not in gone and index.found_in(_leaves(json.loads(raw))):
                    found.add(f"{kind}:{key}")
    return found, short


def citing(con, selection: Selection) -> set:
    """Kept records that name something purged: their reference will lead nowhere. Reported, never changed."""
    found = set()
    for kind, sql, gone in (
            ("item", "SELECT i.id,v.record_json FROM items i JOIN item_versions v ON v.item_id=i.id AND "
             "v.revision=i.current_revision", selection.items),
            ("task", "SELECT task_id,record_json FROM task_versions", selection.tasks),
            ("block", "SELECT sequence,record_json FROM block_versions", selection.blocks),
            ("receipt", "SELECT sequence,record_json FROM request_receipts", selection.receipts)):
        for key, raw in con.execute(sql):
            record = json.loads(raw)
            if kind == "item":
                record = {k: v for k, v in record.items() if k != "id"}
            elif kind == "receipt":
                record = record.get("result")
            if key not in gone and names(record, selection.items, selection.tasks):
                found.add(f"{kind}:{key}")
    return found


def references(record: dict) -> set:
    """Identifiers of other items an item record cites (provenance, replacement, closing, correction audit)."""
    correction = record.get("correction") or {}
    found = {*(record.get("parent_ids") or ()), *(record.get("replaces") or ()), record.get("invalidated_by"),
             (correction.get("compensates") or {}).get("restore_id")}
    for impact in correction.get("impacts") or ():
        found |= {impact.get("target_id"), impact.get("successor_id")}
    return {i for i in found if isinstance(i, str)} - {record.get("id")}


def created(value) -> str | None:
    """A creation time, for a report."""
    try:
        return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None if value is None else str(value)
