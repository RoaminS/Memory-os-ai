"""4.5.0, Lot 8: deliberate faults of the Python code, in memory only, that the bench must detect.

A mutant recompiles ONE function from its own source with ONE replacement and installs it in the running process;
no file is written. A replacement that no longer applies exactly once is an error: the mutant has to be revised.
"""
from __future__ import annotations

import contextlib
import inspect
import sys
import textwrap
from dataclasses import dataclass

from memory_os_v4 import fact_updates, memory, retrieval, secret_guard, server, sqlite_engine, temporal, work_state


@dataclass(frozen=True)
class Mutant:
    name: str
    family: str
    owner: object          # module or class holding the function
    function: str
    old: str
    new: str
    also: tuple = ()       # other modules that imported the function by name
    tables: tuple = ()     # (dict, key) entries that hold the function itself, e.g. ``server.TOOL_HANDLERS``


WORK, FACT, REQUESTS, GUARD = work_state, fact_updates, sqlite_engine.SQLiteRequests, secret_guard.Guard
MUTANTS = (
    # compare-and-set
    Mutant("cas_ignored", "work", WORK, "conflict", "if expected != tag:", "if False:"),
    Mutant("foreign_identity_prefix_only", "work", WORK, "conflict", "expected.split(':')[1] != engine.store.meta['store_instance_id']",
           "expected.split(':')[1][:8] != engine.store.meta['store_instance_id'][:8]"),
    Mutant("malformed_tag_not_foreign", "work", WORK, "conflict", "expected.startswith('w1:') and",
           "expected.count(':') == 2 and expected.startswith('w1:') and"),
    Mutant("foreign_store_accepted_as_stale", "work", WORK, "conflict", "expected.startswith('w1:') and", "False and"),
    Mutant("tag_without_revision", "work", WORK, "etag", "[identity, scope, object_id, revision, *", "[identity, scope, object_id, *"),
    Mutant("revision_not_incremented", "work", WORK, "update", "current['revision'] + 1", "current['revision']"),
    Mutant("revision_skips_one", "work", WORK, "update", "current['revision'] + 1", "current['revision'] + 2"),
    Mutant("unchanged_writes_a_version", "work", WORK, "update", "if task == current:", "if False:"),
    Mutant("other_project_can_update", "work", WORK, "head", "if matches(task['project'], project) else None", ""),
    Mutant("block_reads_its_first_version", "work", WORK, "block_cas", "ORDER BY sequence DESC", "ORDER BY sequence ASC"),
    Mutant("block_limit_ignored", "work", WORK, "block_cas", "len(args.text) > engine.config.block_char_limit", "False"),
    Mutant("legacy_set_overwrites", "work", sqlite_engine.SQLiteBlocks, "set", "getattr(self, 'cas_enabled', False)", "False"),
    # task rules
    Mutant("reopen_not_required", "work", WORK, "update", "if not reopen:", "if False:"),
    Mutant("blank_resolution_accepted", "work", WORK, "update", "(task.get('resolution') or '').strip()", "task.get('resolution')"),
    Mutant("done_without_evidence", "work", WORK, "update", "and task.get('evidence'))", ")"),
    Mutant("open_keeps_blocked_reason", "work", WORK, "update", "task['blocked_reason'] = None", "pass"),
    Mutant("reopening_clears_the_resolution", "work", WORK, "update", "task['blocked_reason'] = None",
           "task['blocked_reason'] = None; task['resolution'] = None if reopen else task['resolution']"),
    # receipts
    Mutant("receipt_not_checked", "work", REQUESTS, "lookup", "if previous is None:", "if True:"),
    Mutant("conflict_accepted", "work", REQUESTS, "lookup", 'if previous["fingerprint"] != fingerprint(operation, payload):', "if False:"),
    Mutant("receipt_scope_ignored", "work", REQUESTS, "lookup", "self.records.get((scope, request_id))",
           "next((r for (_, i), r in self.records.items() if i == request_id), None)"),
    Mutant("implicit_receipt_replays", "work", REQUESTS, "lookup", 'if not previous.get("explicit", True):', "if False:"),
    Mutant("retention_off_by_one", "work", REQUESTS, "complete", "self.implicit_limit - int(implicit)", "self.implicit_limit"),
    Mutant("phantom_receipt_after_rollback", "work", memory.MemoryV4, "_sql_mutation", "self.requests.load()", "pass"),
    Mutant("reads_write_receipts", "work", memory.MemoryV4, "execute_request", "if operation in READ_OPERATIONS:", "if False:"),
    Mutant("purged_receipt_replayed", "work", REQUESTS, "lookup", 'if "purged" in previous:', "if False:"),
    # A replayed answer that is not the first one: its ETag written again at the current epoch, or a field more.
    Mutant("replay_rewrites_the_epoch", "purges", REQUESTS, "lookup", 'return True, json.loads(_json(previous["result"]))',
           """result = json.loads(_json(previous["result"]))
        if "task_id" in result and "etag" in result:
            from types import SimpleNamespace
            from memory_os_v4.work_state import etag
            result["etag"] = etag(SimpleNamespace(store=self.store), result["project"], "task:" + result["task_id"], result["revision"])
        return True, result"""),
    Mutant("replay_adds_a_field", "purges", REQUESTS, "lookup", 'return True, json.loads(_json(previous["result"]))',
           'return True, {**json.loads(_json(previous["result"])), "replayed": True}'),
    Mutant("status_rewrites_the_answer", "purges", server, "_h_request_status", '"result": json.loads(json.dumps(previous["result"]))',
           '"result": {**json.loads(json.dumps(previous["result"])), "replayed": True}', tables=((server.TOOL_HANDLERS, "memory_request_status"),)),
    Mutant("tag_without_epoch", "work", WORK, "etag", "*([epoch] if epoch else [])", ""),
    Mutant("implicit_status_raises", "work", server, "_h_request_status", 'if "result" not in previous:', "if False:",
           tables=((server.TOOL_HANDLERS, "memory_request_status"),)),
    Mutant("replay_refused_while_loading", "work", server._ReplayOnly, "execute_request", "return result if found else",
           "return startup.refusal(self._code) if True else"),
    Mutant("executed_while_loading", "work", server._ReplayOnly, "execute_request", "startup.refusal(self._code)", "action()"),
    Mutant("phantom_block_after_rollback", "work", memory.MemoryV4, "_sql_mutation", "self.blocks.load()", "pass"),
    # validity windows
    Mutant("end_moved_later", "facts", FACT, "replacement_sweep", "if old.valid_until is not None and old.valid_until <= start(new):",
           "if False:", (memory,)),
    Mutant("end_inclusive", "facts", temporal, "is_valid_at", "t >= item.valid_until", "t > item.valid_until", (memory, retrieval)),
    Mutant("start_exclusive", "facts", temporal, "is_valid_at", "t < item.valid_from", "t <= item.valid_from", (memory, retrieval)),
    Mutant("equal_start_closes", "sweeps", FACT, "replacement_sweep", "if i + 1 < len(group) and start(group[i + 1]) > start(old):",
           "if i + 1 < len(group):", (memory,)),
    Mutant("later_successor_preferred", "sweeps", FACT, "replacement_sweep", "start(successor) < start(explicit)",
           "start(successor) > start(explicit)", (memory,)),
    Mutant("replacement_at_equal_start", "facts", FACT, "validate_replacements", "start(item) <= start(old)", "start(item) < start(old)", (memory,)),
    Mutant("ended_target_accepted", "facts", FACT, "validate_replacements", "if old.valid_until is not None and old.valid_until <= start(item):",
           "if False:", (memory,)),
    Mutant("forget_reopens", "facts", memory.MemoryV4, "forget", "item.deleted = True",
           "item.deleted = True\n            for o in self.store.all():\n                if o.invalidated_by == item_id:\n"
           "                    o.valid_until = o.invalidated_by = None\n                    self.store.append(o)"),
    Mutant("empty_window_allowed_at_equality", "facts", temporal, "empty_window", "valid_until <= valid_from",
           "valid_until < valid_from", (fact_updates,)),
    # A coarse clock (about 15 ms under Windows) that the engine would follow as it is.
    Mutant("creation_dates_follow_a_coarse_clock", "facts", memory.MemoryV4, "_created", "return created",
           "return math.floor(now)"),
    Mutant("duplicate_ignores_the_end", "facts", FACT, "duplicate_compatible", "if a.valid_until != b.valid_until:", "if False:", (memory,)),
    # secret guard
    Mutant("only_first_label_tried", "guard", secret_guard.Rule, "first", "for match in self.regex.finditer(text) if",
           "for match in list(self.regex.finditer(text))[:1] if"),
    Mutant("second_scan_ignored", "guard", secret_guard.Rule, "first",
           "added = next(self.scan(text), None) if self.scan is not None else None", "added = None"),
    Mutant("nul_view_dropped", "guard", secret_guard, "_views", 'if "\\x00" in text', "if False"),
    Mutant("depth_limit_passes", "guard", GUARD, "_strings", 'raise ScanLimit("container depth limit")', "continue"),
    Mutant("scan_error_passes", "guard", GUARD, "check", 'raise SecretRefused("secret_scan_failed", operation, catalog=self.catalog) from None\n        if found',
           "return\n        if found"),
    Mutant("free_key_shown", "guard", GUARD, "_strings", 'path + ("<key>",), item', "path + (key,), item"),
    Mutant("one_finding_too_many", "guard", GUARD, "findings", "len(found) >= self.max_findings", "len(found) > self.max_findings"),
)


@contextlib.contextmanager
def installed(mutant: Mutant):
    """The mutant is active inside the ``with`` block, for every module that uses the function."""
    original = inspect.getattr_static(mutant.owner, mutant.function)
    source = textwrap.dedent(inspect.getsource(original))
    old = textwrap.dedent(mutant.old) if "\n" not in mutant.old else mutant.old
    is_method = inspect.isclass(mutant.owner)
    if is_method and "\n" in old:             # the source was shifted left by one level
        old = old.replace("\n    ", "\n")
    new = mutant.new.replace("\n    ", "\n") if is_method else mutant.new
    if source.count(old) != 1:
        raise RuntimeError(f"mutant {mutant.name}: the replaced text occurs {source.count(old)} times, revise the mutant")
    module = sys.modules[mutant.owner.__module__ if is_method else mutant.owner.__name__]
    space: dict = {}
    exec(compile("from __future__ import annotations\n" + source.replace(old, new), f"<mutant {mutant.name}>", "exec"),
         module.__dict__, space)
    places = [mutant.owner, *mutant.also]
    for place in places:
        if place is not mutant.owner and getattr(place, mutant.function) is not original:
            raise RuntimeError(f"mutant {mutant.name}: {place.__name__} does not hold the same function")
    for table, key in mutant.tables:
        if table[key] is not original:
            raise RuntimeError(f"mutant {mutant.name}: the table entry {key} does not hold the same function")
    try:
        for place in places:
            setattr(place, mutant.function, space[mutant.function])
        for table, key in mutant.tables:
            table[key] = space[mutant.function]
        yield
    finally:
        for place in places:
            setattr(place, mutant.function, original)
        for table, key in mutant.tables:
            table[key] = original
