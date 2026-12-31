"""Data model and append-only persistence for Memory OS ai.

``items.jsonl`` is the source of truth: every mutation (create or update)
appends a *full* record; :meth:`Store.load` replays the log keeping the last
record per id. Embeddings are cached separately in ``embeddings.npy`` +
``ids.json`` and ``meta.json`` records the embedding model/dim/version.

4.5.0 (Lot 3): a read writes nothing. The accesses it counts stay in memory until the next mutation (or a clean close),
which stores them APART from the versions: ``access.json`` here, one ``access:<item id>`` row of ``store_metadata`` in
SQLite. Each holds what was counted SINCE the item's own version, which keeps the count it had (4.4.1 wrote it there):
an item's ``access_count`` in memory is the sum of both, so that no write has to touch the two together.

4.5.0 (Lot 3, decision of Romain on 2026-12-18): the items are held in ONE fixed order, ``item_order`` (creation time, event
time, id), on both backends, whatever wrote them and whatever happened since (restart, reads, rollback, ``VACUUM``, purge of
another item). Every list taken in the order of ``all()``, or sorted by a date or a value that leaves ties in it, is
therefore deterministic: the detailed brief, the occurrences, the name of a document, the duplicates of ``consolidate``,
the todos to import. Until 4.4.1 that order came from the history of the store (SQLite: the last version written, which
every read changed).

``written`` ranks the items by their FIRST write (the first line of the log, the first row of ``item_versions``), whatever
wrote them again. Only the neighbours of a document use it (``HybridRetriever._doc_ref_order``): 4.4.1 gave one date and
one creation time to all the chunks of a document it ingested, and only this rank still tells their order. An item written
again keeps its rank; one that was purged, then created again under its id, is a new one.

The order of the items is NOT the order of what a score ranks (search, context, timeline, compact brief): there a tie
goes by id alone, before and after the fusion (see ``retrieval``). ``test_pure_reads_450`` declares and plays the key of
each surface.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from operator import itemgetter
from pathlib import Path
from typing import TYPE_CHECKING

from . import _winfs
from .logsafe import exception_types
from .opening import each

if TYPE_CHECKING:       # 4.5.0 (Lot 2): the data model without numpy (the start of the HTTP server)
    import numpy as np

logger = logging.getLogger("memory_os_v4")

VALID_KINDS = {"episode", "fact", "summary", "procedure", "doc", "belief"}


def text_hash(text: str) -> str:
    """sha1 of whitespace-collapsed, lowercased, accent-stripped text."""
    normalized = unicodedata.normalize("NFKD", text.strip().lower())
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    normalized = " ".join(normalized.split())
    return hashlib.sha1(normalized.encode("utf-8"), usedforsecurity=False).hexdigest()


@dataclass
class MemoryItem:
    """A single memory record. See docs/ARCHITECTURE.md for field semantics."""

    id: str
    kind: str
    text: str
    role: str = "user"
    project: str = "default"
    source: str = "chat_save"
    doc_ref: str | None = None
    parent_ids: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    event_time: float = field(default_factory=time.time)
    valid_from: float | None = None
    valid_until: float | None = None
    invalidated_by: str | None = None
    entities: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    # Keywords (production port of the LoCoMo-validated bench mechanism,
    # 2026-09-14): distinct from `tags` (freeform, caller-set labels like
    # "todo") and from `entities` (heuristically extracted spans). Appended
    # to the INDEXED text (see memory.py `index_text`) for dense/BM25 recall
    # only -- `text` itself (display/context) is never touched. Backward
    # compatible: absent in old `items.jsonl` records, `from_dict` then
    # leaves this at its default (empty list).
    keywords: list[str] = field(default_factory=list)
    # Facets (production port of the LoCoMo-validated bench mechanism,
    # 2026-09-19 -- see facets.py and bench/retrievers.py's
    # `build_facet_index`/`rank_facet_pool`): closed-predicate-vocabulary
    # (subject, predicate, object) triples, already normalized by
    # `facets.normalize_facets` (see memory.py `_build_items`). Indexed by
    # `facets.FacetIndex` for exact (subject, predicate) lookup only --
    # NEVER appended to the indexed text (see memory.py `index_text`), so
    # dense/BM25 recall is completely unaffected by this field. Backward
    # compatible exactly like `keywords`: absent in old `items.jsonl`
    # records, `from_dict` then leaves this at its default (empty list).
    facets: list[dict] = field(default_factory=list)
    # Explicit caller-supplied identity; never inferred from entity names.
    identity: dict | None = None
    replaces: list[str] = field(default_factory=list)
    correction: dict | None = None  # Durable B2 audit; never an authorization.
    importance: float = 0.5
    confidence: float = 1.0
    access_count: int = 0
    last_accessed: float | None = None
    hash: str = ""
    deleted: bool = False
    # 4.4.0 (chantier 5, D11): pointers to code, ``{path, symbol?, line?, commit?}`` in canonical form (see
    # code_anchors.py). Optional and OMITTED from the record when empty, like ``correction``: an item without anchors
    # keeps the exact record, revision and preview digest of 4.3.1. Never indexed nor ranked (D17), never shown by the
    # brief; immutable (every rewrite of the item carries them). Idea and name credited to dosaygo.
    code_anchors: list[dict] = field(default_factory=list)

    def to_dict(self, *, with_anchors: bool = True) -> dict:
        record = asdict(self)
        if self.correction is None:
            record.pop('correction')  # Do not rewrite existing ADD-only authority on access flush.
        if not self.code_anchors or not with_anchors:
            record.pop('code_anchors')  # 4.4.0 (K2): absent when empty; the brief passes with_anchors=False (D17).
        return record

    @classmethod
    def from_dict(cls, d: dict) -> "MemoryItem":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


def _instant(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def item_order(item: "MemoryItem") -> tuple:
    """THE order of the items (4.5.0, Lot 3): creation time, which the engine makes strictly increasing (the order of the
    writes, a conversation's included: ``MemoryV4._created``), then, for the items that 4.4.1 wrote in one call at one
    instant, the time of the event (``consolidate`` keeps the earlier of two duplicates), then the id. Data only: never
    a rowid, which ``VACUUM`` may renumber."""
    return (_instant(item.created_at), _instant(item.event_time), item.id)


def access_counts(document) -> dict[str, tuple[int, float | None]]:
    """``{item id: (accesses, last access)}`` of a stored ``{id: {"count", "last"}}``; ValueError if it is not one."""
    if not isinstance(document, dict):
        raise ValueError("access counts: not an object")
    counts = {}
    for item_id, value in each(document.items()):
        count, last = (value.get("count"), value.get("last")) if isinstance(value, dict) else (None, None)
        if type(count) is not int or count < 1 or isinstance(last, bool) or not isinstance(last, (int, float, type(None))):
            raise ValueError("access counts: invalid entry")
        counts[item_id] = (count, last)
    return counts


def access_document(counts) -> dict:
    return {item_id: {"count": count, "last": last} for item_id, (count, last) in counts.items()}


_FIRST = itemgetter(0)


class Store:
    """Append-only JSONL log of :class:`MemoryItem` plus embedding cache."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.items_path = self.data_dir / "items.jsonl"
        self.meta_path = self.data_dir / "meta.json"
        self.emb_path = self.data_dir / "embeddings.npy"
        self.ids_path = self.data_dir / "ids.json"
        self.chunk_map_path = self.data_dir / "chunk_map.json"
        self.access_path = self.data_dir / "access.json"

        self.items: dict[str, MemoryItem] = {}
        self.written: dict[str, int] = {}       # 4.5.0 (Lot 3): id -> rank of its first write (see the module)
        self.meta: dict = {}
        # 4.5.0 (Lot 3): the accesses counted since each item's version (``id -> (count, last)``), the part of them that
        # no mutation has stored yet, and the ``last_accessed`` of the version itself.
        self._access: dict[str, tuple[int, float | None]] = {}
        self._dirty_access: dict[str, tuple[int, float | None]] = {}
        self._version_accessed: dict[str, float | None] = {}
        # E1 multi_vector: chunk_id -> owning item_id (only populated when
        # config.multi_vector is on; empty dict elsewhere, so vector ids are
        # always item ids and this map is simply never consulted).
        self.chunk_owner: dict[str, str] = {}

        self.load()
        self.load_chunk_map()

    # ------------------------------------------------------------------ log
    def load(self) -> None:
        """Replay ``items.jsonl`` (last record per id wins) and load meta."""
        self.items.clear()
        if self.items_path.exists():
            with self.items_path.open(encoding="utf-8") as fh:
                for line in each(fh):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                        item = MemoryItem.from_dict(rec)
                    except (json.JSONDecodeError, TypeError) as exc:
                        logger.warning("skipping malformed items.jsonl line: %s", exception_types(exc))
                        continue
                    self.items[item.id] = item
        self.written = {item_id: rank for rank, item_id in enumerate(each(self.items))}       # a dict keeps the first line's place
        self._order_items()
        if self.meta_path.exists():
            try:
                self.meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                self.meta = {}
        else:
            self.meta = {}
        self._apply_access(self._stored_access())

    def append(self, item: MemoryItem) -> None:
        self.append_many([item])

    def append_many(self, items: list[MemoryItem]) -> None:
        if not items:
            return
        with self.items_path.open("a", encoding="utf-8") as fh:
            for item in items:
                fh.write(json.dumps(self._version(item), ensure_ascii=False) + "\n")
            self._place_all(items)

    def get(self, item_id: str) -> MemoryItem | None:
        return self.items.get(item_id)

    def _order_items(self) -> None:
        """Put ``items`` in ``item_order``, in place (the dict is shared)."""
        # The keys first, one item at a time (``opening.each``): two items never have the same one (it ends with the id).
        ordered = sorted([(item_order(item), item.id, item) for item in each(self.items.values())], key=_FIRST)
        if [item_id for _, item_id, _ in each(ordered)] != list(self.items):
            self.items.clear()
            self.items.update((item_id, item) for _, item_id, item in each(ordered))

    def _place_all(self, items) -> None:
        """Insert or replace ``items`` keeping ``item_order``, with ONE sort at most: a new item usually goes last (it is
        the latest), and a batch out of order is sorted once, never item by item."""
        unordered = False
        for item in items:
            self.written.setdefault(item.id, len(self.written))
            old = self.items.get(item.id)
            if old is not None:
                unordered = unordered or item_order(old) != item_order(item)
            elif self.items and not unordered:
                unordered = item_order(item) < item_order(next(reversed(self.items.values())))
            self.items[item.id] = item
        if unordered:
            self._order_items()

    def all(self, include_deleted: bool = True) -> list[MemoryItem]:
        if include_deleted:
            return list(self.items.values())
        return [it for it in self.items.values() if not it.deleted]

    def close(self) -> None:
        """JSONL holds no persistent open handle; SQLite overrides this hook."""

    def check_integrity(self) -> bool:
        """Read-only strict source check, unlike the legacy permissive loader.

        Access counters may be dirty in memory. All other persisted known fields
        and IDs must agree; malformed/truncated sources never count as ready.
        """
        try:
            if self.meta_path.exists() and not isinstance(json.loads(self.meta_path.read_bytes()), dict):
                return False
            data = self.items_path.read_bytes() if self.items_path.exists() else b""
            if data and not data.endswith(b"\n"):
                return False
            latest = {}
            for line in data.splitlines():
                if not line.strip():
                    continue
                record = json.loads(line)
                item = MemoryItem.from_dict(record)
                if (not isinstance(item.id, str) or not item.id or item.kind not in VALID_KINDS
                        or not isinstance(item.text, str) or not isinstance(item.project, str)
                        or not item.project or item.project == "*"):
                    return False
                latest[item.id] = record
            if set(latest) != set(self.items):
                return False
            for item_id, record in latest.items():
                current = self.items[item_id].to_dict()
                if any(current[key] != value for key, value in record.items()
                       if key in current and key not in {"access_count", "last_accessed"}):
                    return False
            return True
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return False

    # ------------------------------------------------------------ access log
    def touch(self, item_id: str, t: float | None = None) -> None:
        """Record an access: increments access_count, sets last_accessed.

        In memory only, never a write: stored by the next :meth:`flush_access` (a mutation, a clean close). A process
        that dies before loses these accesses, and nothing else.
        """
        item = self.items.get(item_id)
        if item is None:
            return
        last = t if t is not None else time.time()
        self._count(item, 1, last)
        item.last_accessed = last
        self._dirty_access[item_id] = (self._dirty_access.get(item_id, (0, None))[0] + 1, last)

    def _count(self, item: MemoryItem, count: int, last: float | None) -> None:
        if item.id not in self._access:
            self._version_accessed[item.id] = item.last_accessed
        self._access[item.id] = (self._access.get(item.id, (0, None))[0] + count, last)
        item.access_count += count

    def _apply_access(self, stored: dict[str, tuple[int, float | None]]) -> None:
        """Onto freshly loaded versions: the counts already stored, then those that are still in memory only. An item that
        4.4.1 rewrote in between (a rollback, then 4.5.0 again) has its own later accesses in its version: added."""
        self._access.clear()
        self._version_accessed.clear()
        for counts in (stored, self._dirty_access):
            for item_id, (count, last) in each(counts.items()):
                item = self.items.get(item_id)
                if item is not None:
                    self._count(item, count, last)
                    item.last_accessed = max((t for t in (item.last_accessed, last) if t is not None), default=None)

    def _version(self, item: MemoryItem) -> dict:
        """The record of a new version of ``item``: the access counters of its previous version, the rest being stored
        apart."""
        record = item.to_dict()
        if item.id in self._access:
            record["access_count"] = max(0, record["access_count"] - self._access[item.id][0])
            record["last_accessed"] = self._version_accessed[item.id]
        return record

    def _stored_access(self) -> dict[str, tuple[int, float | None]]:
        try:
            return access_counts(json.loads(self.access_path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("failed to load access counts: %s", exception_types(exc))
            return {}

    def flush_access(self) -> None:
        """Store the accesses counted since the last call. No item version is written (4.4.1 wrote one per item)."""
        if not self._dirty_access:
            return
        partial = self.access_path.with_name(self.access_path.name + ".tmp")
        partial.write_text(json.dumps(access_document(self._access), ensure_ascii=False), encoding="utf-8")
        _winfs.fsync_file(partial)
        _winfs.replace(partial, self.access_path)       # whole or not at all: counts already stored are never lost
        self._dirty_access.clear()

    # -------------------------------------------------------------- meta
    def save_meta(self, meta: dict) -> None:
        self.meta = meta
        self.meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # --------------------------------------------------------- embeddings
    def save_embeddings(self, ids: list[str], vecs: np.ndarray) -> None:
        import numpy as np

        np.save(self.emb_path, vecs.astype(np.float32))
        self.ids_path.write_text(json.dumps(ids), encoding="utf-8")

    def load_embeddings(self) -> tuple[list[str], np.ndarray] | tuple[None, None]:
        if not (self.emb_path.exists() and self.ids_path.exists()):
            return None, None
        try:
            import numpy as np

            vecs = np.load(self.emb_path)
            ids = json.loads(self.ids_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("failed to load embedding cache: %s", exception_types(exc))
            return None, None
        return ids, vecs

    # ------------------------------------------------------- chunk ownership
    def save_chunk_map(self, chunk_owner: dict[str, str] | None = None) -> None:
        """Persist chunk_id -> item_id (E1 multi_vector). No-op file (``{}``)
        when multi_vector is off, so single-vector-per-item stores are
        unaffected and this file is simply absent/empty for them."""
        if chunk_owner is not None:
            self.chunk_owner = chunk_owner
        self.chunk_map_path.write_text(
            json.dumps(self.chunk_owner, ensure_ascii=False), encoding="utf-8"
        )

    def load_chunk_map(self) -> None:
        if not self.chunk_map_path.exists():
            self.chunk_owner = {}
            return
        try:
            self.chunk_owner = json.loads(self.chunk_map_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("failed to load chunk map: %s", exception_types(exc))
            self.chunk_owner = {}
