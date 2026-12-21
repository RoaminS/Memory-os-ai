"""4.5.0, Lot 8: the same random traces in the real Python code and in the Lean models of ``formal/``.

Five families, each drawn from a seed: ``work`` (tasks, blocks, receipts), ``purges`` (answers replayed after the purge of
another project), ``facts`` and ``sweeps`` (validity windows), and ``guard`` (the walk and the scan loop of the secret
guard, with simplified rules). ``work``, ``purges`` and most of ``facts`` go through
``server._dispatch``, hence argument validation, the secret guard, ``execute_request`` and a real SQLite store in a
throwaway directory, lexical profile; no server, no port, no model. A trace gives two lists of lines: the commands read
by ``Replay.lean`` and the answers of the Python code in the notation of ``Replay.lean``. Any difference is a failure.
The notation leaves out what the models do not hold (dates, the epoch of the ETag of an accepted call), so the bench
itself keeps the first answer of every explicit receipt, whole: a replay, or ``memory_request_status``, must give the
same one back, field by field, ETag and epoch included; an answer that is not a replay must carry the current epoch.

What the bench changes in the product, and why: SQLite's ``synchronous`` is off and the store is reset by copying
a pristine database over it (speed; some traces close and reopen the engine); the limit of 256 implicit receipts is
lowered in most traces (to see evictions); ``fault_hook`` raises at a chosen write boundary (rollbacks).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import random
import re
import shutil
import sqlite3
import tempfile
import uuid
from types import SimpleNamespace

from memory_os_v4 import fact_updates, retrieval, secret_guard, server, temporal
from memory_os_v4.config import Config
from memory_os_v4.memory import MemoryV4
from memory_os_v4.store import MemoryItem

CHAR_LIMIT = 40          # block_char_limit of the throwaway engines
STORE = 7                # the code of this store in the models
# Other stores: 9 has its own identity, 10 shares the first 8 characters of this store's identity, 11 is drawn at random.
FOREIGN = (9, 10, 11)
# Strings that begin with ``w1:`` but are no tag: their second field alone decides ``identity_changed``.
ALIENS = {12: "w1:", 13: "w1:zzz", 14: None}   # 14: ``w1:`` and the identity of store 10, without a digest
DAY = 86400
BASE = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(value) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def show(value) -> str:
    """``None`` is ``x``; a list is ``[a,b]``."""
    if value is None:
        return "x"
    return "[" + ",".join(map(str, value)) + "]" if isinstance(value, (list, tuple)) else str(value)


def many(values) -> str:
    return " ".join(map(str, [len(values), *values]))


# ------------------------------------------------------------------------------------------------ codes <-> texts
def text_of(code: int) -> str:
    """0 and 1 are blank, 100-199 exceed the block limit, 200-299 are their cut form."""
    if code < 2:
        return ("", "  \t")[code]
    if 100 <= code < 300:
        long = f"long{code % 100} ".ljust(CHAR_LIMIT + 5, "y")
        return long if code < 200 else long[:CHAR_LIMIT]
    return f"word{code}"


CODES = {text_of(code): code for code in range(300)}
PROJECTS = {"global": 0, "p1": 1, "p2": 2}      # project 0 is NAMED like the global scope
PROJECT_NAMES = {code: name for name, code in PROJECTS.items()}


def owner_of(code):
    return None if code is None else {"client_id": f"c{code}", "client_version": None, "actor_label": None}


def owner_code(value):
    return None if value is None else int(value["client_id"][1:])


def evidence_of(codes) -> list[dict]:
    return [{"type": "item", "ref": f"e{code}", "sha256": None, "note": None} for code in codes]


def evidence_codes(values) -> list[int]:
    return [int(value["ref"][1:]) for value in values]


class Engine:
    """One lexical SQLite engine in a throwaway directory, reset between traces."""

    def __init__(self):
        # Silent while it lives, as it was before once it is closed: the level is that of the whole process, and a
        # level left above CRITICAL hid every later record of ``memory_os_v4`` from the tests that read the log.
        self.quiet, self.loud = logging.getLogger("memory_os_v4"), logging.getLogger("memory_os_v4").level
        self.quiet.setLevel(logging.CRITICAL + 1)
        try:
            self.directory = tempfile.mkdtemp(prefix="memory-os-formal-")
            self.pristine = sqlite3.connect(":memory:")
            self.engine = None
            self.open()
            self.engine.store._connection.backup(self.pristine)
        except BaseException:
            self.quiet.setLevel(self.loud)
            raise

    def open(self):
        server._engine = None
        if self.engine is not None:
            self.engine.requests.implicit_limit = self.limit
            self.engine.close()
        self.engine = MemoryV4(self.directory, Config.lexical(work_state=True, block_char_limit=CHAR_LIMIT))
        for pragma in ("synchronous", "fullfsync", "checkpoint_fullfsync"):
            self.engine.store._connection.execute(f"PRAGMA {pragma}=OFF")
        server._engine = self.engine
        self.identity = self.engine.store.meta["store_instance_id"]

    def reset(self):
        e = self.engine
        e.store.fault_hook = None
        if e._index_error or e.store._poisoned or e.store._connection.in_transaction:
            raise RuntimeError("the engine did not survive the previous trace")
        self.pristine.backup(e.store._connection)
        e.store.load()
        e.store._dirty_access.clear()
        e.blocks.load()
        e.requests.load()
        e._rebuild_sql_indexes()
        self.limit = e.requests.implicit_limit = 256

    def close(self):
        try:
            server._engine = None
            self.engine.store.fault_hook = None
            try:
                self.engine.close()
            finally:
                self.pristine.close()
        finally:
            self.quiet.setLevel(self.loud)
            shutil.rmtree(self.directory, ignore_errors=True)

    def rows(self, sql, *parameters):
        return self.engine.store._connection.execute(sql, parameters).fetchall()


# --------------------------------------------------------------------------------------------------- family: work
FAULTS = ("before_begin", "after_begin", "before_metadata", "after_metadata", "before_receipt_retention",
          "after_receipt_sequence", "before_receipt", "after_receipt", "before_commit", "after_task_version",
          "before_task_current", "after_task_current", "before_block_version", "after_block_version")


class _Loading:
    """The state of ``startup.EngineStartup`` while the encoder loads: the store is open, the operation is not served."""
    refused = None

    @staticmethod
    def refuses(needs_model):
        return "retrieval_initializing"

    @staticmethod
    def store_open():
        return True


class Work:
    """Random calls of the task and block tools; every answer is rewritten in the notation of the model."""

    def __init__(self, shared: Engine, rng: random.Random):
        self.shared, self.rng = shared, rng
        self.lean: list[str] = []
        self.python: list[str] = []
        shared.reset()
        self.limit = rng.choice((1, 2, 3, 5, 256))
        shared.limit = shared.engine.requests.implicit_limit = self.limit
        self.say(f"W {self.limit}", "start")
        self.sent: list[dict] = []            # explicit requests already sent, for replays and conflicts
        self.tags: list[tuple] = []           # (kind, store, epoch, scope, object, revision) seen in an answer
        self.epochs: list[str] = []           # the epoch of each purge, in order: epoch n is self.epochs[n - 1]
        self.purged = False                   # a purged store is refused at opening without its registry: no reopen
        self.next_rid, self.next_auto, self.next_implicit = 1, 50, 1000
        self.foreign_tail = "%024x" % rng.getrandbits(96)     # store 10: the same first 8 characters as this store
        self.foreign_random = "%032x" % rng.getrandbits(128)
        self.auto: dict[int, str] = {}        # task code -> uuid drawn by the server
        self.implicit: dict[str, int] = {}    # id drawn by the server for an implicit receipt -> its code
        self.first: dict[tuple, str] = {}     # (scope, request code) -> the first answer of an explicit receipt, whole

    def say(self, lean: str, python: str):
        self.lean.append(lean)
        self.python.append(python)

    # -- names
    def task_uuid(self, code: int) -> str:
        return self.auto.get(code) or str(uuid.UUID(int=code))

    def task_code(self, value: str) -> int:
        for code, known in self.auto.items():
            if known == value:
                return code
        return uuid.UUID(value).int

    def tag_text(self, tag) -> str | None:
        """Written from the documented format, not with ``work_state.etag``."""
        if tag is None:
            return None
        if tag[0] == "j":
            return ("nope", "w1", f"w1:{self.shared.identity}:{'0' * 64}")[tag[1]]
        if tag[0] == "a":
            return ALIENS[tag[1]] or "w1:" + self.identity_of(10)
        kind, store, epoch, scope, obj, revision = tag
        identity = self.identity_of(store)
        name = f"task:{self.task_uuid(obj)}" if kind == "t" else f"block:{text_of(obj)}"
        stamp = [self.epochs[epoch - 1]] if epoch else []
        return f"w1:{identity}:{sha([identity, PROJECT_NAMES[scope], name, revision, *stamp])}"

    def identity_of(self, store: int) -> str:
        if store == STORE:
            return self.shared.identity
        return {9: "f" * 32, 10: self.shared.identity[:8] + self.foreign_tail, 11: self.foreign_random}[store]

    def tag_shown(self, text: str | None, candidates) -> str:
        if text is None:
            return "x"
        for tag in candidates:
            if self.tag_text(tag) == text:
                kind, store, epoch, scope, obj, revision = tag
                return f"t:{store}:{epoch}:{scope}:{kind}{obj}:{revision}"
        return "unknown-tag"

    @staticmethod
    def tag_lean(tag) -> str:
        return "x" if tag is None else f"{tag[0]} {tag[1]}" if tag[0] in ("j", "a") else " ".join(map(str, tag))

    # -- requests
    def lean_op(self, op: dict) -> str:
        kind = op["kind"]
        if kind == "create":
            return (f"create {op['id']} {op['project']} {op['title']} {show(op['owner'])} {op['next']} "
                    f"{many(op['evidence'])}")
        if kind == "update":
            patch = op["patch"]
            fields = " ".join("-" if name not in patch else show(patch[name])
                              for name in ("title", "status", "owner", "next_action", "blocked_reason", "resolution"))
            evidence = "-" if op["evidence"] is None else many(op["evidence"])
            return (f"update {op['id']} {op['project']} {self.tag_lean(op['tag'])} {fields} "
                    f"{int(bool(patch.get('reopen')))} {evidence} {op['reason']}")
        if kind == "cas":
            evidence = "-" if op["evidence"] is None else many(op["evidence"])
            return (f"cas {show(op['target'])} {op['name']} {self.tag_lean(op['tag'])} {op['text']} {evidence} "
                    f"{op['reason']}")
        if kind == "set":
            return f"set {show(op['target'])} {op['name']} {op['text']} {int(op['append'])}"
        return f"raise {op['project']} {op['n']}"

    def call(self, request: dict) -> tuple[str, dict]:
        """The tool and its arguments. ``variant`` 1 writes the defaults out; ``sent_project`` is the project named by a
        global block call, which changes nothing."""
        op, explicit_defaults = request["op"], request["variant"] == 1
        kind = op["kind"]
        null = {"client_provenance": None} if explicit_defaults else {}
        if kind == "create":
            arguments = {"project": PROJECT_NAMES[op["project"]], "title": text_of(op["title"]), **null}
            if not op.get("auto"):
                arguments["task_id"] = str(uuid.UUID(int=op["id"]))
            if op["owner"] is not None or explicit_defaults:
                arguments["owner"] = owner_of(op["owner"])
            if op["next"] or explicit_defaults:
                arguments["next_action"] = text_of(op["next"])
            if op["evidence"] or explicit_defaults:
                arguments["evidence"] = evidence_of(op["evidence"])
            return "memory_task_create", arguments
        if kind == "update":
            patch = {}
            for name, value in op["patch"].items():
                patch[name] = (value if name in ("status", "reopen") or value is None
                               else owner_of(value) if name == "owner" else text_of(value))
            # ``reopen: false`` is a default: only ``variant`` 1 writes it. Drawn in a patch of variant 0, it gave other raw
            # arguments than its absence, for the same line of the trace.
            if explicit_defaults:
                patch.setdefault("reopen", False)
            elif patch.get("reopen") is False:
                del patch["reopen"]
            arguments = {"project": PROJECT_NAMES[op["project"]], "task_id": self.task_uuid(op["id"]),
                         "expected_etag": self.tag_text(op["tag"]), "patch": patch, "reason": f"reason{op['reason']}",
                         **null}
            if op["evidence"] is not None or explicit_defaults:
                arguments["evidence"] = None if op["evidence"] is None else evidence_of(op["evidence"])
            return "memory_task_update", arguments
        if kind == "cas":
            scope = "global" if op["target"] is None else "project"
            arguments = {"project": PROJECT_NAMES[request["sent_project"]], "scope": scope, "name": text_of(op["name"]),
                         "expected_etag": self.tag_text(op["tag"]), "text": text_of(op["text"]),
                         "reason": f"reason{op['reason']}", **null}
            if op["evidence"] is not None or explicit_defaults:
                arguments["evidence"] = None if op["evidence"] is None else evidence_of(op["evidence"])
            return "memory_block_compare_and_set", arguments
        if kind == "set":
            arguments = {"name": text_of(op["name"]), "text": text_of(op["text"]), **null}
            if op["target"] is None:
                arguments["scope"] = "global"
                if request["sent_project"]:
                    arguments["project"] = PROJECT_NAMES[request["sent_project"]]
            else:
                arguments["project"] = PROJECT_NAMES[op["target"]]
                if explicit_defaults:
                    arguments["scope"] = "project"
            if op["append"] or explicit_defaults:
                arguments["mode"] = "append" if op["append"] else "replace"
            return "memory_block_set", arguments
        return "memory_task_create", {"project": PROJECT_NAMES[op["project"]], "title": f"bad{op['n']}",
                                      "task_id": f"not-a-uuid-{op['n']}", **null}

    @staticmethod
    def scope_of(op: dict):
        """The receipt scope the contract announces: the project, or the global scope of a block."""
        return op["target"] if op["kind"] in ("cas", "set") else op["project"]

    # -- answers
    def shown_task(self, task: dict) -> str:
        return (f"{self.task_code(task['task_id'])}/{task['revision']} p{PROJECTS[task['project']]} "
                f"{CODES[task['title']]} {task['status']} {show(owner_code(task['owner']))} {CODES[task['next_action']]} "
                f"{show(None if task['blocked_reason'] is None else CODES[task['blocked_reason']])} "
                f"{show(None if task['resolution'] is None else CODES[task['resolution']])} "
                f"{show(evidence_codes(task['evidence']))}")

    def given_back(self, key: tuple, result: dict) -> str:
        """What to add to a replayed answer: nothing if it is the first one, unchanged."""
        if key not in self.first:
            return " REPLAY WITHOUT A FIRST ANSWER"
        return "" if canonical_json(result) == self.first[key] else " REPLAY DIFFERS FROM THE FIRST ANSWER"

    def shown_result(self, op: dict, result: dict, fresh: bool = False) -> str:
        """``fresh``: the call has just run, so its ETag is of the current epoch. A replayed answer carries the tag of the
        epoch it was given in; ``given_back`` compares it with the first one."""
        epochs = range(len(self.epochs) if fresh else 0, len(self.epochs) + 1)
        if op["kind"] == "create" and op.get("auto") and result.get("ok"):
            self.auto.setdefault(op["id"], result["task_id"])
        if result.get("ok") is False:
            candidates = [tag for tag in self.tags + ([] if op["kind"] in ("set", "raise") else self.guesses(op))
                          if tag[2] in epochs]
            return f"done refused {result['code']} {self.tag_shown(result.get('current_etag'), candidates)}"
        if op["kind"] == "set":
            if result["name"] != text_of(op["name"]):
                return "wrong-name"
            return f"done legacy {str(result['truncated']).lower()}"
        written = "same" if result.get("unchanged") else "new"
        if op["kind"] == "cas":
            tags = [("b", STORE, epoch, op["target"] or 0, op["name"], result["revision"]) for epoch in epochs]
        else:
            tags = [("t", STORE, epoch, PROJECTS[result["project"]], self.task_code(result["task_id"]), result["revision"])
                    for epoch in epochs]
        tag = next((tag for tag in tags if result["etag"] == self.tag_text(tag)), None)
        if tag is None:
            return "wrong-tag"
        self.tags.append(tag)
        if op["kind"] == "cas":
            return f"done block {written} {result['revision']}"
        return f"done task {written} {self.shown_task(result)}"

    def guesses(self, op: dict) -> list[tuple]:
        """Every tag a refusal may name: the object of the call, at any revision, of any epoch (a replayed refusal)."""
        if op["kind"] == "cas":
            return [("b", STORE, epoch, op["target"] or 0, op["name"], revision) for revision in range(1, 40)
                    for epoch in range(len(self.epochs) + 1)]
        return [("t", STORE, epoch, op["project"], op["id"], revision) for revision in range(1, 40)
                for epoch in range(len(self.epochs) + 1)]

    def shown_reply(self, op: dict, result: dict, fresh: bool) -> str:
        error = result.get("error")
        if result.get("ok") is False and error is not None:
            if error.startswith("request_purged"):
                return "request_purged"
            if error.startswith("request_id already used"):
                return "request_conflict"
            return "implicit_no_replay" if error.startswith("Implicit receipt") else "failed"
        if result.get("ok") is False and result.get("outcome") == "not_started":
            return "failed"                      # a WorkError raised inside the transaction: ``cas_required``
        return self.shown_result(op, result, fresh)

    # -- steps
    def send(self, request: dict, rid, fault: bool, loading: bool = False):
        """One mutation. ``rid`` None lets the server draw the id of an implicit receipt. ``loading``: the call comes
        while the engine is still loading (Lot 2): ``server._startup`` says so, everything after it is the product's."""
        op, engine = request["op"], self.shared.engine
        name, arguments = self.call(request)
        if rid is not None:
            arguments["request_id"] = self.rid_text(rid)
        fired = []
        if fault:
            point = self.rng.choice(FAULTS)

            def hook(label):
                if label == point and not fired:
                    fired.append(label)
                    raise RuntimeError("injected fault")
            engine.store.fault_hook = hook
        last = self.shared.rows("SELECT COALESCE(MAX(sequence),0) FROM request_receipts")[0][0]
        server._startup = _Loading() if loading else None
        try:
            result = server.local_call(name, arguments)
        finally:
            engine.store.fault_hook = None
            server._startup = None
        written = self.shared.rows("SELECT request_id FROM request_receipts WHERE sequence>? AND scope<>'__engine_internal__'", last)
        shown = self.shown_reply(op, result, bool(written))
        if rid is not None and written:
            self.first[self.scope_of(op), rid] = canonical_json(result)
        elif rid is not None and shown.startswith("done "):
            shown += self.given_back((self.scope_of(op), rid), result)
        code = rid
        if rid is None:
            code = self.implicit_code()
            if written:
                self.implicit[written[0][0]] = code
        self.say(f"{'Y' if loading else 'Q'} {show(self.scope_of(op))} {code} {int(rid is not None)} {int(bool(fired))} {request['variant']} "
                 f"{request['sent_project']} {self.lean_op(op)}", shown)
        self.sent.append({**request, "rid": code})

    def implicit_code(self) -> int:
        self.next_implicit += 1               # never reused, even when the call wrote no receipt
        return self.next_implicit

    def reopen(self):
        """Closing writes one implicit receipt in the internal scope, so it can evict another one."""
        self.shared.open()
        self.shared.engine.requests.implicit_limit = self.limit
        (drawn, scope), = self.shared.rows("SELECT request_id,scope FROM request_receipts ORDER BY sequence DESC LIMIT 1")
        code = self.implicit_code()
        self.implicit[drawn] = code
        self.say(f"O {code}", "reopened" if scope == "__engine_internal__" else f"closed in {scope}")

    def purge(self, project: int):
        """The rows of a project purge (``purge_rows``: selection, plan, execution, commitment), in one transaction of
        the live engine, then its caches reloaded. The registry files and backups of ``memory-os-admin purge`` are not
        made: the store would then be refused at its next opening, so no trace reopens it afterwards."""
        from memory_os_v4 import purge_rows
        engine, rng = self.shared.engine, self.rng
        connection = engine.store._connection
        connection.execute("PRAGMA secure_delete=ON")
        epoch = "%032x" % rng.getrandbits(128)
        with engine._lock, engine.store.transaction():
            selection = purge_rows.for_project(connection, {PROJECT_NAMES[project]})
            purge_rows.execute(engine.store, selection, purge_rows.plan(connection, selection, "%032x" % rng.getrandbits(128)))
            purge_rows.record_commitment(engine.store, {"registry_id": "%032x-%032x" % (rng.getrandbits(128), rng.getrandbits(128)),
                                                        "entries": len(self.epochs) + 1, "head": "%064x" % rng.getrandbits(256),
                                                        "epoch": epoch})
        engine.store.load()
        engine.store.load_chunk_map()
        engine.blocks.load()
        engine.requests.load()
        engine._rebuild_sql_indexes()
        self.epochs.append(epoch)
        self.purged = True
        self.say(f"P {project}", "purged")

    def read(self):
        """A pure read (4.5.0, Lot 3): no receipt, no version, no transaction; the dump shows it."""
        rng = self.rng
        tasks = [tag for tag in self.tags if tag[0] == "t"]
        name, arguments = rng.choice((
            ("memory_task_get", {"project": rng.choice(("p1", "p2", "global")), "include_history": rng.random() < 0.5,
                                 "task_id": self.task_uuid(rng.choice(tasks)[4] if tasks else 1)}),
            ("memory_task_list", {"project": rng.choice(("p1", "p2")), "status": ["open", "blocked", "done"]}),
            ("memory_block_get", {"project": "p1", "name": text_of(rng.choice((4, 5)))}),
            ("memory_search", {"query": "word40", "project": "p1"})))
        result = server.local_call(name, arguments)
        # A read answers, or says that the task is not there; anything else is a difference.
        self.say("R", "read" if result.get("ok") is not False or result.get("code") == "not_found"
                 else f"read refused: {result.get('code')} {result.get('error')}")

    def rid_text(self, code: int) -> str:
        for drawn, known in self.implicit.items():
            if known == code:
                return drawn
        return f"r{code}"

    def status(self, request: dict, rid: int):
        scope = self.scope_of(request["op"])
        if scope is not None:   # only a global block call names a project it does not write: elsewhere it IS the scope
            request = {**request, "sent_project": scope}
        name, arguments = self.call(request)
        result = server.local_call("memory_request_status", {
            "request_id": self.rid_text(rid), "operation": name, "raw_args_sha256": sha(arguments),
            "scope": json.dumps(["global", "global"] if scope is None else ["project", PROJECT_NAMES[scope]]),
            "store_instance_id": self.shared.identity})
        if result.get("ok") is False:
            shown = "error"
        elif result["status"] == "unknown":
            shown = "unknown" if result.get("reason") == "implicit_receipt_without_result" else f"unknown {result.get('reason')}"
        elif result["status"] == "completed":
            shown = "completed " + self.shown_result(request["op"], result["result"]).removeprefix("done ")
            shown += self.given_back((scope, rid), result["result"])
        else:
            shown = result["status"]
        self.say(f"S {show(scope)} {rid} {request['variant']} {request['sent_project']} {self.lean_op(request['op'])}", shown)

    def dump(self):
        engine = self.shared.engine
        tasks = [json.loads(row[0]) for row in self.shared.rows("SELECT record_json FROM task_versions ORDER BY rowid")]
        blocks = []
        for sequence, record in self.shared.rows("SELECT sequence,record_json FROM block_versions ORDER BY sequence"):
            block = json.loads(record)
            blocks.append(f"{sequence} {show(None if block['scope'] == 'global' else PROJECTS[block['project']])} "
                          f"{CODES[block['name']]} {CODES[block['text']]} {show(evidence_codes(block.get('evidence', [])))}")
        receipts = []
        for sequence, scope, rid, record in self.shared.rows(
                "SELECT sequence,scope,request_id,record_json FROM request_receipts ORDER BY sequence"):
            kind, project = json.loads(scope) if scope != "__engine_internal__" else ("internal", None)
            code = self.implicit[rid] if rid in self.implicit else int(rid[1:])
            value = json.loads(record)
            receipts.append(f"{sequence}:{'99' if kind == 'internal' else show(None if kind == 'global' else PROJECTS[project])}:{code}:"
                            f"{'e' if value['explicit'] else 'i'}{'p' if 'purged' in value else ''}")
        counter = self.shared.rows("SELECT value FROM receipt_counter")[0][0]
        heads = self.shared.rows("SELECT count(*) FROM task_current c WHERE revision<>(SELECT max(revision) FROM "
                                 "task_versions v WHERE v.task_id=c.task_id)")[0][0]
        coherent = not heads and engine.requests.check_integrity() and engine.blocks.check_integrity()
        self.say("D", f"epoch={len(self.epochs)} tasks={';'.join(map(self.shown_task, tasks))} blocks={';'.join(blocks)} counter={counter} "
                      f"receipts={show(receipts)}" + ("" if coherent else " MEMORY DIFFERS FROM THE DATABASE"))

    # -- generation
    def pick_tag(self, kind: str, wanted: tuple):
        """Mostly the last tag seen for the object, sometimes an older one, another object's, a foreign or a broken one."""
        rng, mine = self.rng, [tag for tag in self.tags if (tag[0], *tag[3:5]) == (kind, *wanted)]
        draw = rng.random()
        if draw < 0.72 and mine:
            return max(mine, key=lambda tag: (tag[2], tag[5]))
        if draw < 0.85 and mine:
            return rng.choice(mine)
        if draw < 0.90 and self.tags:
            return rng.choice(self.tags)
        if draw < 0.93:
            return (kind, rng.choice(FOREIGN), len(self.epochs), *wanted, 1)
        if draw < 0.95:
            return ("a", rng.choice(tuple(ALIENS)))
        if draw < 0.97:
            return ("j", rng.randrange(3))
        return (kind, STORE, len(self.epochs), *wanted, rng.randint(1, 5))

    def evidence(self):
        return [self.rng.randint(1, 4) for _ in range(self.rng.choice((0, 1, 1, 2)))]

    def new_op(self) -> dict:
        rng, draw = self.rng, self.rng.random()
        tasks = [tag for tag in self.tags if tag[0] == "t"]
        blocks = [tag for tag in self.tags if tag[0] == "b"]
        if draw < 0.18 or (draw < 0.66 and not tasks and rng.random() < 0.8):
            auto = rng.random() < 0.25
            if auto:
                self.next_auto += 1
            return {"kind": "create", "id": self.next_auto if auto else rng.randint(1, 3), "auto": auto,
                    "project": rng.choice((0, 1, 1, 2)), "title": rng.randint(10, 13),
                    "owner": rng.choice((None, 1, 2)), "next": rng.choice((0, 1, 20, 21)), "evidence": self.evidence()}
        if draw < 0.66:
            scope, task = rng.choice(tasks)[3:5] if tasks and rng.random() < 0.95 else (rng.randint(0, 2), rng.randint(1, 3))
            patch = self.patch()
            evidence = rng.random() < (0.7 if patch.get("status") == "done" else 0.3)
            return {"kind": "update", "id": task, "project": scope if rng.random() < 0.95 else rng.randint(0, 2),
                    "tag": self.pick_tag("t", (scope, task)), "patch": patch,
                    "evidence": self.evidence() if evidence else None, "reason": rng.randint(1, 3)}
        if draw < 0.86:
            target, name, tag = rng.choice((None, 0, 1)), rng.choice((4, 5)), None
            if blocks and rng.random() < 0.7:     # code 0 is the global scope or the project of that name
                scope, name = rng.choice(blocks)[3:5]
                target = rng.choice((None, 0)) if scope == 0 else scope
            if rng.random() < (0.12 if blocks else 0.75):
                pass
            else:
                tag = self.pick_tag("b", (target or 0, name))
            return {"kind": "cas", "target": target, "name": name, "tag": tag, "reason": rng.randint(1, 3),
                    "text": rng.choice((0, 40, 40, 41, 41, 42, 150)), "evidence": self.evidence() if rng.random() < 0.3 else None}
        if draw < 0.97:
            return {"kind": "set", "target": rng.choice((None, 0, 1)), "name": rng.randint(4, 9),
                    "text": rng.choice((0, 40, 41, 151)), "append": rng.random() < 0.3}
        return {"kind": "raise", "project": rng.randint(0, 2), "n": rng.randint(1, 2)}

    def patch(self) -> dict:
        rng, patch = self.rng, {}
        if rng.random() < 0.55:
            patch["status"] = rng.choice(("open", "open", "blocked", "done", "done"))
            if patch["status"] == "blocked" and rng.random() < 0.7:
                patch.update(blocked_reason=rng.choice((1, 30, 31)), next_action=rng.choice((1, 20, 21)))
            if patch["status"] == "done" and rng.random() < 0.75:
                patch["resolution"] = rng.choice((1, 33, 34))
        for name, values in (("title", (10, 11)), ("owner", (None, 1, 2)), ("next_action", (0, 20)),
                             ("blocked_reason", (None, 30)), ("resolution", (None, 33))):
            if rng.random() < 0.15:
                patch.setdefault(name, rng.choice(values))
        if rng.random() < 0.3:
            patch["reopen"] = rng.random() < 0.8
        return patch

    def diverge(self, op: dict) -> dict:
        """The same call with one other content, or with a null in place of an absent field."""
        rng, op = self.rng, json.loads(json.dumps(op))
        if op.get("tag") is not None:
            op["tag"] = tuple(op["tag"])
        if op["kind"] == "create":
            op["title"] = 14
        elif op["kind"] == "update":
            name = rng.choice(("owner", "blocked_reason", "resolution", "title", "reason"))
            if name == "reason":
                op["reason"] += 10
            elif name == "title":
                op["patch"]["title"] = 14
            elif name in op["patch"] and op["patch"][name] is None:
                del op["patch"][name]
            else:
                op["patch"][name] = None
        elif op["kind"] in ("cas", "set"):
            op["text"] = 43
        else:
            op["n"] += 10
        return op

    def play(self):
        rng = self.rng
        for _ in range(rng.randint(4, 14)):
            draw = rng.random()
            fault = rng.random() < 0.07
            if draw < 0.30 and self.sent:
                past = rng.choice(self.sent)
                request = {key: past[key] for key in ("op", "variant", "sent_project")}
                if rng.random() < 0.4:
                    request["variant"] = 1 - request["variant"]
                if rng.random() < 0.3:
                    request["op"] = self.diverge(request["op"])
                if self.scope_of(request["op"]) is None and rng.random() < 0.3:
                    request["sent_project"] = rng.randint(0, 2)
                if rng.random() < 0.25:
                    self.status(request, past["rid"])
                else:
                    self.send(request, past["rid"], fault, loading=rng.random() < 0.15)
            elif draw < 0.34:
                self.status({"op": self.new_op(), "variant": 0, "sent_project": 1}, rng.randint(1, 9))
            elif draw < 0.3425 and not self.purged:
                self.reopen()
            elif draw < 0.36:
                self.read()
            elif draw < 0.37:
                self.purge(rng.choice((0, 1, 1, 2)))
            else:
                op = self.new_op()
                sent = self.scope_of(op) if self.scope_of(op) is not None else rng.randint(0, 2)
                request = {"op": op, "variant": rng.choice((0, 0, 1)), "sent_project": sent}
                if op["kind"] == "set" and rng.random() < 0.7:
                    self.send(request, None, fault)
                else:
                    self.next_rid += 1
                    self.send(request, self.next_rid if rng.random() < 0.95 else rng.randint(1, self.next_rid), fault)
        self.dump()


class Purges(Work):
    """Answers given before the purge of ANOTHER project, asked again after it: the first answers, unchanged, the epoch of
    their ETag included, while new answers carry the new epoch. Then a random trace of ``Work`` goes on from there."""

    def ask(self, op: dict):
        self.next_rid += 1
        sent = self.rng.randint(0, 2) if self.scope_of(op) is None else self.scope_of(op)
        self.send({"op": op, "variant": self.rng.choice((0, 1)), "sent_project": sent}, self.next_rid, False)

    def play(self):
        rng = self.rng
        kept, purged = rng.sample((0, 1, 2), 2)
        for task, project in ((1, kept), (2, purged)):
            self.ask({"kind": "create", "id": task, "auto": False, "project": project, "title": 10, "owner": 1, "next": 20,
                      "evidence": self.evidence()})
        update = {"kind": "update", "id": 1, "project": kept, "tag": ("t", STORE, 0, kept, 1, 1), "patch": {"title": 11},
                  "evidence": None, "reason": 1}
        self.ask(update)                                      # accepted
        self.ask({**update, "patch": {"title": 12}})          # refused: a stale tag, and the current one in the answer
        self.ask({"kind": "cas", "target": rng.choice((None, kept)), "name": 4, "tag": None, "text": 40, "evidence": None,
                  "reason": 1})
        before = list(self.sent)
        for project in (purged, rng.choice((purged, 3 - kept - purged))):
            self.purge(project)
            for past in before:
                request = {key: past[key] for key in ("op", "variant", "sent_project")}
                if rng.random() < 0.3:
                    self.status(request, past["rid"])
                self.send(request, past["rid"], False, loading=rng.random() < 0.3)
        super().play()


# -------------------------------------------------------------------------------------------------- family: facts
REFUSALS = (("duplicate item id", "duplicate_id"), ("valid_until must be later", "empty_window"),
            ("replacement target must be", "bad_target"), ("replacement must become", "not_later"),
            ("replacement target is no longer", "target_ended"))


def iso(day: int) -> str:
    return (BASE + dt.timedelta(days=day)).isoformat()


def day(timestamp):
    """The integer of the model; a time off the grid is shown as it is, hence a difference."""
    if timestamp is None:
        return None
    days = (timestamp - BASE.timestamp()) / DAY
    return int(days) if days == int(days) else days


def lean_fact(f: dict) -> str:
    identity = "x" if f["identity"] is None else " ".join(map(str, f["identity"]))
    return (f"{f['id']} {f['project']} {f['fact']} {f['text']} {f['start']} {f['legacy']} {show(f['fin'])} "
            f"{show(f['closed_by'])} {identity} {many(f['replaces'])} {f['deleted']} {f['created']}")


def item_id(code: int) -> str:
    return f"i{code:05d}"


def id_code(value):
    return None if value is None else int(value[1:])


def shown_items(items) -> str:
    return show([f"{id_code(i.id)}:{day(fact_updates.start(i))}:{show(day(i.valid_until))}:{show(id_code(i.invalidated_by))}:"
                 f"{'d' if i.deleted else 'l'}" for i in sorted(items, key=lambda i: i.id)])


def shown_pairs(pairs) -> str:
    return show([f"{a}>{b}" for a, b in sorted((id_code(a), id_code(b)) for a, b in pairs)])


class Facts:
    """``memory_add_facts`` and ``memory_forget`` on a real engine, then the views at dates."""

    def __init__(self, shared: Engine, rng: random.Random):
        self.shared, self.rng = shared, rng
        self.lean, self.python = ["T"], ["start"]
        shared.reset()
        self.ids: list[int] = []
        self.past: list[dict] = []
        self.crowd = rng.random() < 0.05
        self.count = 0

    def say(self, lean: str, python: str):
        self.lean.append(lean)
        self.python.append(python)

    def draw(self) -> dict:
        rng = self.rng
        self.count += 1
        code = rng.choice(self.ids) if self.ids and rng.random() < 0.03 else self.count
        if self.past and rng.random() < 0.18:     # an earlier assertion again, at the same date or a little later
            again = rng.choice(self.past)
            later = rng.choice((0, 0, 1, 3))
            return {**again, "id": code, "created": self.count, "start": again["start"] + later, "replaces": [],
                    "fin": again["fin"], "text": again["text"] if rng.random() < 0.8 else 1}
        fact = int(rng.random() < 0.93)
        start = rng.randint(0, 12)
        identity = None
        if fact and rng.random() < 0.6:
            identity = (rng.choice((1, 1, 2)), rng.choice((1, 1, 1, 2)), int(rng.random() < 0.85))
        replaces = []
        if fact and self.ids and rng.random() < 0.35:
            pool = self.ids + [99]
            replaces = list(dict.fromkeys(rng.choice(pool) for _ in range(rng.choice((1, 1, 2, 5)))))
        if self.crowd and fact:                   # many states begin together, so that one fact closes more than 3
            start, identity = (1, (1, 1, 1)) if rng.random() < 0.7 else (2, (1, 1, 1))
        return {"id": code, "project": 1 if self.crowd else rng.choice((1, 1, 1, 2)), "fact": fact, "text": rng.randint(1, 6), "start": start,
                "legacy": 0, "fin": start + rng.randint(-2, 8) if rng.random() < 0.2 else None, "closed_by": None,
                "identity": identity, "replaces": replaces, "deleted": 0, "created": self.count}

    def wire(self, f: dict) -> dict:
        rng = self.rng
        text = rng.choice(("Statement {0}", "statement  {0}.", " STATEMENT {0}!")).format("abcdefg"[f["text"]] * 3)
        fact = {"text": text, "item_id": item_id(f["id"]), "kind": "fact" if f["fact"] else "procedure",
                "entities": ["Statement"]}
        if rng.random() < 0.5:
            fact.update(valid_from=iso(f["start"]), event_time=iso(rng.randint(0, 12)))
        else:
            fact["event_time"] = iso(f["start"])
        if f["fin"] is not None:
            fact["valid_until"] = iso(f["fin"])
        if f["identity"] is not None:
            subject, predicate, single = f["identity"]
            fact["identity"] = {"subject_id": f"s{subject}", "predicate": f"p{predicate}",
                                "cardinality": "single" if single else "multi"}
        if f["replaces"]:
            fact["replaces"] = [item_id(i) for i in f["replaces"]]
        return fact

    def add(self):
        f = self.draw()
        result = server.local_call("memory_add_facts", {"project": f"p{f['project']}", "facts": [self.wire(f)]})
        if result.get("ok") is False:
            code = result.get("code")
            shown = "refused " + ("too_many_impacts" if code == "impacts_confirmation_required" else "empty_window"
                                  if code == "empty_validity_window" else next(
                (name for start, name in REFUSALS if result.get("error", "").startswith(start)), "unknown"))
        elif result["deduped"]:
            shown = f"deduped {id_code(result['deduped'][0])}"
        else:
            shown = "added " + shown_pairs(result["superseded"]) if result["added"] == [item_id(f["id"])] else "wrong-id"
            self.ids.append(f["id"])
            self.past.append(f)
        self.say(f"A {lean_fact(f)}", shown)

    def forget(self):
        code, project = self.rng.choice(self.ids + [98]), self.rng.choice((1, 1, 1, 2))
        result = server.local_call("memory_forget", {"item_id": item_id(code), "project": f"p{project}", "reason": "test"})
        self.say(f"F {code} {project}", f"forgotten {str(result.get('forgotten') == [item_id(code)]).lower()}")

    def view(self):
        project, at = self.rng.choice((1, 1, 2)), self.rng.randint(-1, 14)
        if self.rng.random() < 0.3:
            # The whole search path: every text holds the word of the query.
            result = server.local_call("memory_search", {"query": "statement", "top_k": 200, "project": f"p{project}",
                                                        "at_time": iso(at)})
            ids = [hit["id"] for hit in result["hits"]]
        else:
            timestamp = BASE.timestamp() + at * DAY
            ids = [i.id for i in self.shared.engine.store.all(True)
                   if retrieval._passes_filters(i, None, f"p{project}", timestamp)]
        self.say(f"V {project} {at}", show(sorted(map(id_code, ids))))

    def play(self):
        rng = self.rng
        for _ in range(rng.randint(4, 13)):
            draw = rng.random()
            if draw < 0.62 or not self.ids or self.crowd:
                self.add()
            elif draw < 0.72:
                self.forget()
            elif draw < 0.725:
                self.shared.open()
            else:
                self.view()
        # The supersession sweep of a consolidation finds nothing to do on a memory the engine wrote.
        self.say("Z x", shown_pairs(fact_updates.replacement_sweep(self.shared.engine.store, dry_run=True)))
        records = self.shared.rows("SELECT v.record_json FROM items i JOIN item_versions v ON v.item_id=i.id AND "
                                   "v.revision=i.current_revision")
        items = sorted((MemoryItem.from_dict(json.loads(row[0])) for row in records), key=lambda i: i.id)
        # 4.5.0 (Lot 3): creation dates strictly increase in the order of the writes (here, the order of the ids).
        ordered = all(a.created_at < b.created_at for a, b in zip(items, items[1:]))
        self.say("E", shown_items(items) + ("" if ordered else " CREATION DATES OUT OF ORDER"))


class Shelf:
    """The part of ``Store`` the sweep uses, without a file."""

    def __init__(self):
        self.items: dict[str, MemoryItem] = {}

    def get(self, key):
        return self.items.get(key)

    def all(self, include_deleted=True):
        return [i for i in self.items.values() if include_deleted or not i.deleted]

    def append(self, item):
        self.items[item.id] = item


class Sweeps:
    """``replacement_sweep`` on arbitrary records, those the engine never writes included (no ``valid_from``, equal
    ``created_at``, open windows with a successor, deleted facts)."""

    def __init__(self, _shared, rng: random.Random):
        self.rng, self.lean, self.python = rng, ["T"], ["start"]

    def play(self):
        rng, shelf = self.rng, Shelf()
        codes = rng.sample(range(1, 30), rng.randint(2, 8))
        base = BASE.timestamp()
        for code in codes:
            start = rng.randint(0, 6)
            f = {"id": code, "project": rng.choice((1, 1, 2)), "fact": int(rng.random() < 0.9), "text": 1, "start": start,
                 "legacy": int(rng.random() < 0.2), "fin": rng.randint(0, 9) if rng.random() < 0.3 else None,
                 "closed_by": None, "deleted": int(rng.random() < 0.12), "created": rng.randint(0, 2),
                 "identity": (1, rng.choice((1, 1, 2)), int(rng.random() < 0.85)) if rng.random() < 0.65 else None,
                 "replaces": rng.sample(codes, rng.choice((0, 0, 1, 2)))}
            identity = None
            if f["identity"]:
                identity = {"subject_id": "s", "predicate": f"p{f['identity'][1]}",
                            "cardinality": "single" if f["identity"][2] else "multi"}
            shelf.append(MemoryItem(
                id=item_id(code), kind="fact" if f["fact"] else "belief", text="t", project=f"p{f['project']}",
                created_at=float(f["created"]), event_time=base + start * DAY,
                valid_from=None if f["legacy"] else base + start * DAY,
                valid_until=None if f["fin"] is None else base + f["fin"] * DAY, identity=identity,
                replaces=[item_id(i) for i in f["replaces"]], deleted=bool(f["deleted"])))
            self.lean.append(f"L {lean_fact(f)}")
            self.python.append("loaded")
        for _ in range(rng.randint(1, 3)):
            focus = shelf.get(item_id(rng.choice(codes))) if rng.random() < 0.6 else None
            pairs = fact_updates.replacement_sweep(shelf, project=focus and focus.project, focus=focus)
            self.lean += [f"Z {show(focus and id_code(focus.id))}", "E"]
            self.python += [shown_pairs(pairs), shown_items(shelf.all())]
        for _ in range(3):
            project, at = rng.choice((1, 2)), rng.randint(-1, 9)
            self.lean.append(f"V {project} {at}")
            self.python.append(show(sorted(id_code(i.id) for i in shelf.all() if retrieval._passes_filters(
                i, None, f"p{project}", base + at * DAY))))


# -------------------------------------------------------------------------------------------------- family: guard
ALPHABET = {0: "\x00", 1: " ", 2: "/", 3: "=", **{10 + i: str(i) for i in range(10)}, 20: "A", 21: "B", 30: "c", 31: "d"}
LETTERS = {char: code for code, char in ALPHABET.items()}


class _Broken:
    """A value whose reading raises, as a damaged object would."""
    model_fields = {"f0": None}

    @property
    def f0(self):
        raise RuntimeError("A=c1c1c1 unreadable")


def toy_rule(rule_id: str, label: str, resumes: bool) -> secret_guard.Rule:
    """The rule of ``Guard.Toy``: its v1 pattern and, for a v2 rule, a second scan that resumes after each label (the
    semantics of ``Resume.afterLabel``, written here for the toy pattern; the product's ``_assignments`` is not it)."""
    def accept(match):
        value = match.group("v")
        return value[0] != "/" and any(char.isdigit() for char in value)
    pattern = label + "=(?P<v>[^\\x00 ]{3,}+)"
    regex = re.compile(pattern)

    def after_labels(text):
        position = 0
        while position <= len(text):
            match = regex.match(text, position)
            if match is None:
                position += 1
            elif accept(match):
                yield (match.start(), match.start("v"), match.end("v"))
                position = match.start("v")
            else:
                position = match.start("v")
    return secret_guard.Rule.compile(rule_id, pattern, accept, "match", scan=after_labels if resumes else None)


class Walks:
    """``Guard.check`` on random nested arguments, with the two toy rules of ``Guard.lean``."""

    RULES = {"toy_a": 1, "toy_b": 2}

    def __init__(self, _shared, rng: random.Random):
        self.rng, self.lean, self.python = rng, [], []

    def text(self) -> tuple[str, str]:
        rng, codes = self.rng, []
        for _ in range(rng.randint(0, 4)):
            if rng.random() < 0.6:                # a whole candidate: accepted, a path, no digit, or too short
                codes += (rng.choice((20, 20, 21)), 3, *rng.choice(((30, 11, 12), (2, 30, 11), (30, 31, 30), (11, 12))))
            codes += rng.choice(((20, 3), (21, 3, 2), (1,), (1,), (1,), (31,), (2, 30), (11, 10, 11), (20,), (3,), ()))
        if rng.random() < 0.15:
            codes = [code for char in codes for code in (char, 0)]
        return "s " + many(codes), "".join(ALPHABET[code] for code in codes)

    def tree(self, level: int):
        rng, draw = self.rng, self.rng.random()
        if level == 0 or draw < 0.5:
            if draw < 0.02:
                return "e", _Broken()
            return ("o", rng.choice((None, 3, True, 1.5))) if draw < 0.06 else self.text()
        children = [self.tree(level - 1) for _ in range(rng.choice((0, 1, 2, 3)))]
        if draw < 0.68:
            return " ".join([f"n {len(children)}", *(f"i {i} {lean}" for i, (lean, _) in enumerate(children))]), \
                rng.choice((list, tuple))(value for _, value in children)
        if draw < 0.84:
            node = type("Model", (), {"model_fields": {f"f{i}": None for i in range(len(children))}})()
            for i, (_, value) in enumerate(children):
                setattr(node, f"f{i}", value)
            return " ".join([f"n {len(children)}", *(f"f {i} {lean}" for i, (lean, _) in enumerate(children))]), node
        pairs, result = [], {}
        for lean, value in children:
            key_lean, key = self.text()
            if key not in result:
                result[key] = value
                pairs.append(f"k {key_lean} k {lean}")
        return " ".join([f"n {2 * len(pairs)}", *pairs]), result

    def play(self):
        rng = self.rng
        depth, limit = rng.randint(1, 4), rng.randint(1, 4)
        v2 = int(rng.random() < 0.6)
        guard = secret_guard.Guard([toy_rule("toy_a", "A", v2), toy_rule("toy_b", "B", v2)], catalog="toy",
                                   max_depth=depth, max_findings=limit)
        self.lean.append(f"G {depth} {limit} 2 1 20 {v2} 2 21 {v2}")
        self.python.append("start")
        for _ in range(rng.randint(1, 4)):
            lean, value = self.tree(4)
            try:
                guard.check("memory_chat_save", value)
                shown = "clean"
            except secret_guard.SecretRefused as refusal:
                answer = refusal.response()
                shown = answer["code"]
                if shown == "secret_detected":
                    found = [f"{f['field']}:{self.RULES.get(f['pattern'])}" for f in answer["findings"]]
                    shown += f" {str(answer['findings_truncated']).lower()} {show(found)}"
                # These characters appear in values only: neither the findings nor the log line may hold one.
                if any(char in json.dumps(answer["findings"]) + refusal.log_fields() for char in "=/AB"):
                    shown += " VALUE SHOWN"
            self.lean.append(f"K {lean}")
            self.python.append(shown)


# ---------------------------------------------------------------------------------------------------------- traces
FAMILIES = {"work": Work, "facts": Facts, "sweeps": Sweeps, "guard": Walks, "purges": Purges}


def trace(family: str, seed: int, number: int, shared: Engine | None) -> SimpleNamespace:
    """Trace ``number`` of ``family``: a function of (family, seed, number) and of the code under test only."""
    player = FAMILIES[family](shared, random.Random(f"{family}:{seed}:{number}"))
    try:
        player.play()
    except Exception as exc:  # noqa: BLE001 - an unexpected exception of the code under test is a difference
        missing = len(player.lean) - len(player.python)
        player.python += ["?"] * missing
        player.lean.append("D" if family in ("work", "purges") else "E" if family in ("facts", "sweeps") else "K o")
        player.python.append(f"EXCEPTION {type(exc).__name__}: {exc}")
    return SimpleNamespace(family=family, number=number, lean=player.lean, python=player.python)


def time_modules():
    """The modules holding a reference to ``is_valid_at`` (for the mutants)."""
    return (temporal, retrieval)
