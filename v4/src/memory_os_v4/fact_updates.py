"""Conservative duplicate and replacement rules shared by writes and upkeep.

Embedding similarity is evidence for retrieval, never proof of contradiction.
A single-valued identity is an explicit assertion by the caller that the opaque
subject id and predicate describe one state; multi-valued identities coexist.
"""
from __future__ import annotations

from .projects import matches

from collections import defaultdict
import time
import unicodedata

from .store import MemoryItem, Store
from .temporal import empty_window
from .identity_policy import validate_new_identity


# The code is ``empty_validity_window``; a fixed text, which quotes nothing of the caller.
EMPTY_WINDOW = ("valid_until must be later than valid_from: this fact would never be valid; nothing was stored. "
                "valid_from defaults to event_time, then to now: give the start of a fact that has already ended. "
                "valid_until is exclusive, and a date alone is midnight UTC: for a whole day, give the next day.")


def mutation_policy():
    """Describe enforced rules; legacy cosine knobs cannot change these rules."""
    return {"supersession": "explicit_replaces_or_single_identity",
            "deduplication": "normalized_assertion_with_compatible_identity_scope_and_validity",
            "cosine_mutations": False}


def start(item: MemoryItem) -> float:
    return item.valid_from if item.valid_from is not None else item.event_time


def refuse_empty_windows(facts: list[dict], event_time: float | None = None, now: float | None = None) -> None:
    """4.5.0, Lot 1: refuse a CALL that gives a fact (any kind) an end at or before its start: it would be stored and
    never valid at any time. ``facts`` are client facts; their times are resolved as the write resolves them
    (``valid_from``, else ``event_time``, else a date of the text unless it would empty the window, else the call's
    ``event_time``, else ``now``: the one instant of the call, that the write uses too).

    The server runs it on the whole batch after the lookup of the receipt (an accepted ``request_id`` still replays)
    and before any write. Only new facts of a call come here: stored items, migrations and restorations are not judged,
    and :func:`replacement_sweep` never closes a fact at or before its own start."""
    if all(not isinstance(fact, dict) or fact.get("valid_until") is None for fact in facts):
        return
    from .corrections import CorrectionError
    from .extract import normalize_client_facts
    normalized = normalize_client_facts(facts)
    default = event_time if event_time is not None else time.time() if now is None else now
    refused = []
    for index, fact in enumerate(normalized):
        began = fact["event_time"] if fact["event_time"] is not None else default
        if empty_window(fact["valid_from"] if fact["valid_from"] is not None else began, fact["valid_until"]):
            refused.append(index)
    if refused:
        raise CorrectionError("empty_validity_window", EMPTY_WINDOW, details={"fact_indexes": refused})


def duplicate_compatible(a: MemoryItem, b: MemoryItem) -> bool:
    if a.project != b.project or a.kind != b.kind or a.identity != b.identity:
        return False
    if set(a.entities) != set(b.entities):
        return False
    # Explicit updates must survive dedup, including a reversion to old text.
    if b.replaces:
        return False
    if a.invalidated_by is not None or b.invalidated_by is not None:
        return False
    if a.valid_until != b.valid_until:
        return False
    if a.valid_until is not None and start(a) != start(b):
        return False
    # Do not merge an earlier assertion into a not-yet-valid future state.
    if start(b) < start(a):
        return False
    return True


def equivalent_assertions(a: MemoryItem, b: MemoryItem) -> bool:
    """Conservative assertion equality; retrieval tokenization is lossy.

    Preserve stopwords/negation, word order, accents, signs, decimal points,
    single-character values and internal punctuation. Only whitespace, case
    and terminal sentence periods/exclamation marks are ignored.
    """
    def normalized(text: str) -> str:
        return " ".join(unicodedata.normalize("NFKC", text).casefold().split()).rstrip(".!")
    return normalized(a.text) == normalized(b.text)


def validate_replacements(item: MemoryItem, store: Store) -> None:
    if item.identity is not None:
        validate_new_identity(item.identity)
    if empty_window(start(item), item.valid_until):
        from .corrections import CorrectionError
        raise CorrectionError("empty_validity_window", EMPTY_WINDOW)
    for old_id in item.replaces:
        old = store.get(old_id)
        if old is None or old.deleted or old.kind != "fact" or old.project != item.project:
            raise ValueError("replacement target must be a live fact in the same project")
        if old.id == item.id or start(item) <= start(old):
            raise ValueError("replacement must become valid strictly after its target")
        if old.valid_until is not None and old.valid_until <= start(item):
            raise ValueError("replacement target is no longer valid at the update time")


def replacement_sweep(store: Store, *, project: str | None = None, dry_run: bool = False,
                      focus: MemoryItem | None = None) -> list[tuple[str, str]]:
    facts = [it for it in store.all(False) if it.kind == "fact" and (matches(it.project, project))]
    if focus is not None:
        targets = set(focus.replaces) | {focus.id}
        facts = [it for it in facts if it.id in targets or
                 (focus.identity is not None and focus.identity.get("cardinality") == "single"
                  and it.identity == focus.identity)]
    facts.sort(key=lambda it: (start(it), it.created_at, it.id))
    links: dict[str, MemoryItem] = {}
    groups: dict[tuple, list[MemoryItem]] = defaultdict(list)
    by_id = {it.id: it for it in facts}
    for new in facts:
        for old_id in new.replaces:
            old = by_id.get(old_id)
            if old is not None and old.project == new.project and start(new) > start(old):
                links.setdefault(old_id, new)
        if new.identity and new.identity.get("cardinality") == "single":
            key = (new.project, new.identity["subject_id"], new.identity["predicate"])
            groups[key].append(new)
    for group in groups.values():
        # Equal-start assertions coexist; each closes only at the next
        # strictly later state. Walk backwards to avoid an all-pairs scan.
        successor = None
        for i in range(len(group) - 1, -1, -1):
            old = group[i]
            if i + 1 < len(group) and start(group[i + 1]) > start(old):
                successor = group[i + 1]
            if successor is not None:
                explicit = links.get(old.id)
                if explicit is None or start(successor) < start(explicit):
                    links[old.id] = successor
    pairs = []
    for old_id, new in links.items():
        old = store.get(old_id)
        if old.valid_until is not None and old.valid_until <= start(new):
            continue
        pairs.append((old_id, new.id))
        if not dry_run:
            old.valid_until = start(new)
            old.invalidated_by = new.id
            store.append(old)
    return pairs
