"""``MemoryV4`` façade: the single entry point wiring store, embedder, vector
index, BM25, entities, retrieval, blocks, and consolidation together.
"""

from __future__ import annotations

import logging
import math
import os
import re
import sqlite3
import time
import uuid
import weakref
from contextlib import contextmanager, nullcontext
from functools import wraps
from itertools import chain
from pathlib import Path
from threading import RLock

import numpy as np

from . import code_anchors as anchors_mod
from . import consolidate as consolidate_mod
from . import onnx_embed
from .blocks import BlockStore
from .bm25 import BM25Index
from .config import Config, LEXICAL_MARKER, PROFILE_LEXICAL, ProfileError
from .projects import ProjectRegistry, matches
from .embed import Embedder, HashEmbedder
from .engine_errors import OpeningAborted, RetrievalInitializing, RetrievalUnavailable
from .model_loading import VerifiedEmbedder
from .entities import EntityIndex, extract_entities
from .extract import normalize_client_facts
from .facets import FacetIndex, normalize_facets
from .fact_updates import (
    duplicate_compatible, equivalent_assertions, refuse_empty_windows, validate_replacements, replacement_sweep,
)
from .llm import LLMClient
from .idempotency import RequestJournal, sync_sources
from .maintenance import MaintenancePolicy, WritePolicy, READ_OPERATIONS
from .writer_lock import WriterLock
from .migrate import read_v3_log
from .opening import checkpoint, each, forget, stoppable, stopped, unwatch, watched
from .retrieval import HybridRetriever, SearchHit, mmr
from .store import MemoryItem, Store, text_hash
from .temporal import is_valid_at, recency_weight
from .text import chunk_text, contextual_header, date_str, lexical_tokens
from .vector_index import VectorIndex

logger = logging.getLogger("memory_os_v4")


# 4.5.0 (Lot 3): how far ahead of the clock a creation date is still followed (``MemoryV4._created``).
FUTURE_CREATION_S = 60.0

_PENDING_RE = re.compile(r"\bTODO\b|\ba faire\b|\bà faire\b|\bnext step\b|\bprochaine etape\b", re.IGNORECASE)


def _make_embedder(config: Config) -> Embedder | HashEmbedder:
    if config.embed_model == "hash":
        return HashEmbedder(dim=config.hash_dim)
    if onnx_embed.selected(config.embed_model):  # 4.5.0: experimental, chosen by name, never a fallback
        return onnx_embed.OnnxEmbedder(config.embed_model, config.device, config.embed_max_seq_length,
                                       config.embed_batch_size, config.embed_dtype)
    # 4.3.1 (D4 option A): loaded from a verified absolute path only, never a name relative to the cwd.
    return VerifiedEmbedder(config.embed_model, config.device, config.embed_max_seq_length,
                            config.embed_batch_size, config.embed_dtype)


def _module_available(name: str) -> bool:
    """Presence of a top-level module, without importing it."""
    import importlib.util
    import sys

    if name in sys.modules:
        return sys.modules[name] is not None
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _require_semantic_closure(config: Config) -> None:
    """Semantic profile only: refuse before any file when the ML closure is not installed.

    FAISS is always needed (the vector index exists even with the hash encoder, with
    use_dense=False and with a deferred model); torch, sentence-transformers and transformers
    unless the encoder is ``hash``. The experimental ONNX encoder has its own list
    (``onnx_embed.require``). Never called in the lexical profile; never a fallback.
    """
    if onnx_embed.named(config.embed_model):
        return onnx_embed.require(config, _module_available)
    modules = ["faiss"] if config.embed_model == "hash" else [
        "faiss", "torch", "sentence_transformers", "transformers"]
    missing = [name for name in modules if not _module_available(name)]
    if missing:
        raise ProfileError(
            "semantic_dependency_missing",
            "The semantic retrieval profile needs packages that are not installed (" + ", ".join(missing)
            + "). Install memory-os-ai[semantic], or select the lexical profile explicitly "
            "(Config.lexical() or MEMORY_V4_RETRIEVAL_PROFILE=lexical); there is no automatic fallback")


def _package_version():
    # Lazy import: __init__ defines __version__ after importing this facade.
    from . import __version__
    return __version__


def _require_final_version():
    """A lexical store is stamped with the running version and refused on reopening unless that
    version is a final ``X.Y.Z`` >= 4.1.0: refuse a dev/rc build before anything is touched."""
    from .sqlite_store import lexical_version_ok

    version = _package_version()
    if not lexical_version_ok(version):
        raise ProfileError(
            "profile_version_not_final",
            f"The lexical profile only runs on a final X.Y.Z release >= 4.1.0 (running {version!r}): the store "
            "would be stamped with a version that every later open refuses; nothing was created or modified")


def index_text(item: MemoryItem, config: Config) -> str:
    """Context-enriched dense text; legacy BM25 also indexes this string.
    scoped_literal BM25 indexes item.text independently (production
    port of the LoCoMo-validated bench mechanism, 2026-09-14 -- see
    `bench/retrievers.py`'s `V4EnrichedRetriever` "facts+keywords" mode).

    ``contextual_header(item) + "\\n" + item.text``, plus
    ``" | keywords: k1, k2, ..."`` appended when `config.index_keywords` is
    on AND `item.keywords` is non-empty. `item.text` itself is never
    touched -- this only changes what gets embedded/tokenized, never what is
    displayed or returned to a caller. Duplicate decisions use normalized
    assertion equality, independently of these retrieval signals. A no-op (byte-identical
    to the pre-keywords header+text string) for any item with no keywords,
    so every existing caller is unaffected by default.
    """
    text = f"{contextual_header(item)}\n{item.text}"
    if config.index_keywords and item.keywords:
        text += " | keywords: " + ", ".join(item.keywords)
    return text


def lexical_index_tokens(item: MemoryItem, config: Config) -> list[str]:
    text = item.text if config.bm25_profile == "scoped_literal" else index_text(item, config)
    return lexical_tokens(text, config)


def _requires_open(method):
    """Hold the facade lock and reject stale handles after their lease was released."""
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self._lock:
            self._ensure_open()
            if method.__name__ not in {'status', 'flush', 'session_brief', 'add_facts'}:
                self.ensure_retrieval()
            return method(self, *args, **kwargs)
    return guarded


def _atomic_mutation(method):
    """JSONL keeps its existing semantics; SQLite commits the whole facade call."""
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self._one_creation_clock():    # 4.5.0 (Lot 3): the items of the whole call keep their order
            if method.__name__ == 'add_facts' and kwargs.get('mode') == 'preview':
                return method(self, *args, **kwargs)
            self.require_writes()
            if self.config.store_backend != "sqlite_s1":
                return method(self, *args, **kwargs)
            request_id = (kwargs.get('request_id') if method.__name__ == 'add_facts' and not self._mutation_depth
                          else None)
            scope = (str(kwargs.get('project', args[1] if len(args) > 1 else 'default')) if request_id
                     else '__engine_internal__')
            return self._sql_mutation(method.__name__, {"args": args, "kwargs": kwargs},
                                      lambda: method(self, *args, **kwargs), request_id=request_id, scope=scope)
    return guarded


class StoreCloseError(RuntimeError):
    """``store.close()`` returned but the SQLite connection is still open: the lease is kept."""


def _connection_closed(store) -> bool:
    """Effective closure of a store: it has no SQLite connection, or that connection is closed.

    ``total_changes`` is the probe: it raises ``ProgrammingError`` on a closed connection, never
    touches the database and, unlike ``execute``, is not subject to the same-thread check (the
    garbage collector may run the finalizer on any thread).
    """
    connection = getattr(store, "_connection", None)
    if connection is None:
        return True
    try:
        connection.total_changes
    except sqlite3.ProgrammingError:
        return True
    return False


# Releases that failed and are still holding their lease: a handle to retry them once the
# ``weakref.finalize`` of a collected engine is consumed. The exclusion itself does not rely on this
# reference (interpreter shutdown clears it) but on the descriptor reserved with the lease (WriterLock).
_UNRELEASED: set = set()


class _EngineRelease:
    """Idempotent, retryable release of an engine: close every SQLite connection, THEN the lease.

    Shared by ``MemoryV4.close()``, the failed-constructor path and the automatic finalizer
    (garbage collection, interpreter exit). It never references the engine: it holds the stores
    and the lock themselves, so neither can be collected before it has run.

    The writer lease is released ONLY once every owned store is effectively closed, i.e. its
    ``close()`` returned AND its SQLite connection is verified closed (``_connection_closed``).
    Releasing earlier would let the next engine probe a -wal/-shm pair that this connection
    deletes when it is closed or destroyed afterwards. If any close fails, or returns with the
    connection still open, the lease is KEPT, the first error propagates, the stores that did
    close are forgotten (never closed twice) and the others stay pending. Calling the object
    again (``engine.close()`` does) retries only the pending stores and releases the lease once
    they are all closed. After a success every further call is a no-op.

    The engine reserves its lease (``WriterLock.reserve``) BEFORE any SQLite open: the lock
    descriptor is duplicated into a raw integer that no Python object owns, so the kernel lock
    never depends on the lifetime of the lock object, and keeping it after a failed release
    allocates nothing (no late ``dup`` that descriptor exhaustion could defeat). When nobody can
    retry any more (the engine was collected, or the
    interpreter is exiting) the exclusion lasts until the process itself is gone, whatever the
    order in which interpreter shutdown destroys the lock and the connection: a connection closed
    late by that shutdown is closed under the lease. The release also keeps itself in
    ``_UNRELEASED`` (a retry handle; the guarantee does not rely on it). Keeping the lease too
    long is the accepted failure mode; giving it up over an open connection is not.

    A forked child closes nothing: the inherited connection and lease belong to the parent
    (``WriterLock.close`` only drops the child's descriptor, it never unlocks from a fork).
    """

    __slots__ = ("owner_pid", "stores", "writer_lock", "released", "_guard")

    def __init__(self, owner_pid: int, stores: list, writer_lock: WriterLock) -> None:
        self.owner_pid = owner_pid
        self.stores = stores  # the engine appends to this very list; closed stores are removed
        self.writer_lock = writer_lock
        self.released = False
        self._guard = RLock()

    def __call__(self) -> None:
        with self._guard:
            if self.released:
                return
            if os.getpid() == self.owner_pid:
                errors = []
                for store in reversed(list(self.stores)):
                    try:
                        store.close()
                        if not _connection_closed(store):
                            raise StoreCloseError(
                                "SQLite connection still open after close(); writer lease kept")
                    except BaseException as error:  # keep closing the others; the lease stays held
                        errors.append(error)
                    else:
                        self.stores.remove(store)
                if errors:
                    # The lease is already independent of every Python object (descriptor reserved
                    # at acquisition): nothing below is needed for the exclusion, nothing can lose it.
                    self.writer_lock.pin()  # a mark; allocation-free, cannot fail
                    _UNRELEASED.add(self)  # retry handle only
                    raise errors[0]
            self.writer_lock.close()
            self.released = True
            _UNRELEASED.discard(self)


def _release_engine(owner_pid: int, stores: list, writer_lock: WriterLock) -> None:
    """One-shot form of ``_EngineRelease``: same guarantees (a failing close keeps the lease)."""
    _EngineRelease(owner_pid, stores, writer_lock)()


class MemoryV4:
    """Local-first long-term memory engine façade. Thread-safe via a single RLock."""

    def __init__(self, data_dir: str | None = None, config: Config | None = None, *, defer_retrieval=False,
                 aborted=None, encoder=None) -> None:
        # 4.5.0 (Lot 2): ``aborted()`` true, the opening of an existing store ends at its next element, wherever it is
        # (``opening``), as a failed one does (connections closed, then the lease): OpeningAborted. ``encoder`` (v5): the
        # encoder of this configuration, already loaded by the caller BEFORE the lease (``server._open_engine``, JSONL),
        # used instead of loading it here.
        self.config = config or Config.from_env()
        if data_dir is not None:
            self.config.data_dir = data_dir
        self.projects = ProjectRegistry.load(self.config.project_registry)
        self._lock = RLock()

        self.config.validate_lexical_policy()
        # Frozen at construction, like the maintenance and write policies.
        self._lexical = self.config.retrieval_profile == PROFILE_LEXICAL
        if self._lexical:
            _require_final_version()
        self._maintenance_policy = MaintenancePolicy(self.config.maintenance_mode)
        self._write_policy = WritePolicy(self.config.write_mode)
        if not self._lexical:
            _require_semantic_closure(self.config)
        self.data_dir = Path(self.config.data_dir).expanduser()
        if self.config.store_backend not in {"jsonl", "sqlite_s1"}:
            raise ValueError("Unknown store backend; choose jsonl or experimental sqlite_s1")
        if self.config.store_backend == "sqlite_s1":
            from .sqlite_store import validate_sqlite_target
            validate_sqlite_target(self.data_dir)
        elif (self.data_dir / "store.sqlite3").exists():
            raise ValueError("SQLite store present: explicit backend selection required; "
                             "no implicit downgrade")
        # Probe 1: read-only, before the directory, the writer lease or any mutating open. It never
        # opens SQLite where a side file could be created (a -wal/-shm pair defers to probe 2).
        probed = self._probe_store_profile() if self.config.store_backend == "sqlite_s1" else None
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self._closed = False
        self._mutation_depth = 0
        self._call_now: float | None = None       # 4.5.0: see _one_now
        self._creation_depth = 0                  # 4.5.0 (Lot 3): see _one_creation_clock
        self._creation_decided = False
        self._pure_read_depth = 0                 # 4.5.0 (Lot 3): see _pure_read
        self._index_error = False
        self._writer_lock = WriterLock(self.data_dir)
        # The raw descriptor that keeps the lease after a failed release exists BEFORE probe 2 and
        # any SQLite open; if it cannot be reserved the lease is given back and the open refused.
        self._writer_lock.reserve()
        # Every store the engine opens is appended here; the finalizer closes them BEFORE releasing
        # the lease, on every path (close(), garbage collection, interpreter exit).
        self._owned_stores: list = []
        # One release state shared by close(), a failed constructor and the automatic finalizer:
        # a release that failed (lease kept) stays retryable after the finalizer is consumed.
        self._release = _EngineRelease(os.getpid(), self._owned_stores, self._writer_lock)
        self._writer_finalizer = weakref.finalize(self, self._release)
        # A new SQLite store is never left half made (no identity, no profile): short, it is always finished.
        existing = probed is None or probed.state != "new"
        with stoppable(aborted if existing else None):
            self._open(probed, defer_retrieval, encoder, aborted)

    def _open(self, probed, defer_retrieval, encoder, aborted) -> None:
        """The opening proper, under the writer lease: whatever fails here closes the connections, then the lease."""
        try:
            if self.config.store_backend == "sqlite_s1":
                from .sqlite_store import SQLiteStore
                from .sqlite_engine import SQLiteBlocks, SQLiteRequests
                # Probe 2, complete, under the writer lease and BEFORE the constructor (which
                # already enables WAL, migrates and initializes the change journal).
                # Authoritative: its own refusal prevails. A probe 1 deferred to the lease (-wal/-shm
                # pair present, nothing opened) saw an existing store and nothing else.
                leased = self._probe_store_profile(under_lease=True)
                if (leased.state != "existing") if probed.state == "deferred_to_lease" else (leased != probed):
                    raise ProfileError("store_profile_unverifiable",
                                       "The store changed while it was being opened; nothing was modified, retry")
                probed = leased
                # The store registers itself in the owned list as soon as its connection exists:
                # a constructor that fails with its connection still open keeps the lease too.
                self.store = SQLiteStore(self.data_dir, owned=self._owned_stores)
                from .purge_registry import gate
                gate(self.store)  # 4.5.0 (Lot 5): an older copy of a purged store is refused, never served
                self.requests = SQLiteRequests(self.store)
                self.blocks = SQLiteBlocks(self.store, self.config.block_char_limit)
                self.blocks.mutate = self._sql_mutation
                self.blocks.cas_enabled = self.config.work_state
            else:
                self.store = Store(self.data_dir)
                self._owned_stores.append(self.store)
                self.requests = RequestJournal(self.data_dir)
                self.blocks = BlockStore(self.data_dir / "blocks.jsonl", self.config.block_char_limit)
                owner = weakref.ref(self)

                def block_write_guard():
                    engine = owner()
                    if engine is None:
                        raise RuntimeError("Block handle outlived its memory engine")
                    engine._ensure_open()
                    engine.require_writes()
                    if engine.store.meta.get('inactive_block_cas'):
                        from .work_state import WorkError
                        raise WorkError('backend_unsupported')

                self.blocks.write_guard = block_write_guard
            # Enrolment identifies this store lineage, NOT freshness of a restored snapshot.
            self.store.meta.setdefault("store_instance_id", uuid.uuid4().hex)
            if self._lexical and probed.state == "new":
                # One document, written once with the identity: a clean marked store always has a version.
                self.store.meta["retrieval_profile"] = dict(LEXICAL_MARKER)
                self.store.meta["version"] = _package_version()
            self.store.save_meta(dict(self.store.meta))
            if self.config.store_backend != "sqlite_s1":
                sync_sources(self.data_dir)
            # SQLite work authority must open without resolving a GPU, reading
            # model weights or importing neural runtimes. Retrieval is explicit
            # on its first operation; JSONL/default behavior is unchanged.
            # The lexical profile has no encoder and no vector: retrieval is ready at open.
            self._retrieval_ready = self._lexical or not (
                self.config.store_backend == 'sqlite_s1'
                and (self.config.work_state or defer_retrieval) and self.config.embed_model != 'hash')
            self._retrieval_initializing = False
            self._retrieval_loading = False     # 4.5.0 (Lot 2): a background load is under way (load_retrieval)
            self._prefetched: dict = {}         # its vectors, text -> vector, until the indexes are installed
            self.embedder = ((encoder if encoder is not None else _make_embedder(self.config))
                             if self._retrieval_ready and not self._lexical else None)
            self._embedding_cache = None
            if self.config.store_backend == "sqlite_s1" and not self._lexical:
                from .sqlite_embeddings import SQLiteEmbeddings
                self._embedding_cache = SQLiteEmbeddings(self.store)
            self.llm = LLMClient()

            self._bm25_path = self.data_dir / "bm25.json"
            self._entities_path = self.data_dir / "entities.json"
            # facet_channel (2026-09-19): derived state only, never persisted to
            # its own file (see facets.py's `FacetIndex` docstring) -- always
            # starts empty and is fully repopulated by `_reconcile_indexes()`
            # below from the live items' own (already-durable) `.facets`.
            self.facet_index = FacetIndex()

            if self._lexical:
                self.vector_index = None  # never a VectorIndex: no FAISS, no vector, by profile
                self._rebuild_bm25_entities()
            elif not self._retrieval_ready:
                self.vector_index = VectorIndex(self.store.meta.get('dim') or 1)
                self._rebuild_bm25_entities()
            else:
                self._init_indexes()

            self.retriever = HybridRetriever(
                self.store,
                self.embedder,
                self.vector_index,
                self.bm25,
                self.entities,
                self.config,
                facet_index=self.facet_index,
            ) if self._retrieval_ready else None
            self.last_consolidated: float | None = self.store.meta.get("last_consolidated")
            checkpoint()                # the last one: nothing is written on the way out of an opening that was stopped
            if self.config.store_backend == "sqlite_s1":
                unwatch(self.store._connection)
        except BaseException as exc:
            self._closed = True
            if isinstance(exc, OpeningAborted) or stopped():
                forget(exc)
            # Connections first, then the lease. If a close fails here the lease stays held until
            # the process ends (nobody holds this engine to retry) and that error propagates.
            self._release()
            self._writer_finalizer.detach()
            if isinstance(exc, Exception) and not isinstance(exc, OpeningAborted) and aborted is not None and aborted():
                # A statement interrupted by the stop, or a check that could not end because of it.
                raise OpeningAborted("stopped while the store was being opened") from exc
            raise

    def _probe_store_profile(self, *, under_lease=False):
        """Read-only profile probe; raises the store refusal of the requested profile, if any."""
        from .sqlite_store import probe_retrieval_profile, profile_refusal

        finding = probe_retrieval_profile(self.data_dir, under_lease=under_lease)
        refusal = profile_refusal(finding, self.config.retrieval_profile)
        if refusal is not None:
            raise ProfileError(*refusal)
        return finding

    def ensure_retrieval(self):
        """Initialize attested retrieval on demand; failure never disables tasks.

        A stored profile describes historical vectors, not currently loaded
        weights. Always attest/rebuild with the configured encoder before use.
        """
        with self._lock:
            self._ensure_open()
            if self._retrieval_ready:
                return
            if self._retrieval_loading:
                # 4.5.0 (Lot 2): never wait here (the caller may hold a transaction) and never load twice.
                raise RetrievalInitializing('The retrieval encoder is being loaded; nothing was executed')
            self._install_retrieval(lambda: _make_embedder(self.config))

    def _install_retrieval(self, encoder) -> None:
        """Under the facade lock: the encoder (``encoder()``), the indexes, the retriever; all of them or none."""
        self._retrieval_initializing = True
        try:
            self.embedder = encoder()
            self._init_indexes()
            self.retriever = HybridRetriever(self.store, self.embedder, self.vector_index,
                self.bm25, self.entities, self.config, facet_index=self.facet_index)
            self._retrieval_ready = True
        except BaseException as exc:
            self.embedder, self.retriever = None, None
            if stopped():               # v7: the process ends, this engine is about to be closed: nothing is built again
                forget(exc)
                unwatch(self.store._connection)
                if not self.store._poisoned:
                    self.store.load_chunk_map()     # as stored: never a part of the new one
                raise OpeningAborted("stopped while the indexes were being installed") from exc
            if hasattr(self, '_attested_encoding_profile'):
                del self._attested_encoding_profile
            self.vector_index = VectorIndex(self.store.meta.get('dim') or 1)
            self._rebuild_bm25_entities()
            if not isinstance(exc, Exception):
                raise
            raise RetrievalUnavailable('Configured retrieval model unavailable; work authority remains ready') from exc
        finally:
            self._retrieval_initializing = False

    def load_retrieval(self) -> None:
        """4.5.0 (Lot 2): :meth:`ensure_retrieval` for a background thread: the weights are loaded and the corpus texts
        missing from the vector cache are encoded WITHOUT the facade lock, which is taken only to read what is missing
        and to install the indexes. Meanwhile the operations that need no model are served, and the others are refused
        at once (:class:`RetrievalInitializing`). Same encoder, same grouping of the texts to encode and same cache keys
        as the synchronous path: the vectors are the same. SQLite with a deferred encoder; otherwise nothing is left to
        load. Raises :class:`RetrievalUnavailable` when the model cannot be used; the engine stays open. Inside
        ``opening.stoppable`` (``startup``), a stop ends what is done under the facade lock at its next element, so that the
        engine can be closed: ``OpeningAborted``."""
        with self._lock:
            self._ensure_open()
            if self._retrieval_ready:
                return
            if self._retrieval_loading:
                raise RetrievalInitializing('The retrieval encoder is being loaded; nothing was executed')
            self._retrieval_loading = True
        try:
            try:
                embedder = _make_embedder(self.config)
                dim, attested = embedder.dim, self._attest_encoder(embedder)      # loads the weights
                profile = self._vector_cache_profile(embedder, attested)
                for rows in (self._corpus_texts, self._corpus_chunks):
                    with self._lock:
                        self._ensure_open()
                        missing = self._embedding_cache.missing(
                            rows(), dim, profile, reverify=not onnx_embed.reused_across_sessions(attested))
                    if missing:
                        self._prefetched.update(zip(missing, embedder.encode(missing)))
            except OpeningAborted:
                raise
            except Exception as exc:
                if self._closed:
                    raise
                raise RetrievalUnavailable(
                    'Configured retrieval model unavailable; work authority remains ready') from exc
            with self._lock:
                self._ensure_open()
                self._attested_encoding_profile = attested
                with watched(self.store._connection):
                    self._install_retrieval(lambda: embedder)
        finally:
            with self._lock:
                self._prefetched = {}
                self._retrieval_loading = False

    def _live(self) -> list[MemoryItem]:
        """``store.all(include_deleted=False)``, for the opening: the stop is seen at each item (``opening``)."""
        return [it for it in each(self.store.items.values()) if not it.deleted]

    def _corpus_texts(self) -> list[str]:
        return [index_text(it, self.config) for it in each(self._live())]

    def _corpus_chunks(self) -> list[str]:
        return self._chunk_rows(self._live())[1]

    def _encode_missing(self, texts):
        """The encoder behind the vector cache: the vectors ``load_retrieval`` computed ahead, else the model."""
        if texts and all(text in self._prefetched for text in each(texts)):
            return np.stack([self._prefetched[text] for text in each(texts)])
        return self.embedder.encode(texts)

    def _ensure_open(self) -> None:
        self._writer_lock.assert_owner()
        if self._closed or self._release.released:
            raise RuntimeError("Memory engine is closed; open a new engine or use the shared HTTP server")
        if getattr(self.store, "_poisoned", False):
            raise RuntimeError("SQLite commit outcome uncertain; inspect/reopen before further operations")
        if self._index_error:
            raise RuntimeError("Derived index rebuild failed; reopen before further operations")

    def close(self) -> None:
        """Flush, close every SQLite connection, then release the lifetime writer lease.

        The lease is released even when flushing fails, but ONLY once every connection is
        effectively closed. If a close fails the error propagates, the engine is closed for
        operations and still holds the lease: call ``close()`` again to retry the remaining
        closes and release it. Idempotent once released.
        """
        with self._lock:
            if self._release.released:
                self._closed = True
                return
            try:
                # A store whose last transaction was cut by a stop (``load_retrieval``) accepts nothing more.
                cut = not self._retrieval_ready and getattr(self.store, "_poisoned", False)
                if not self._closed and self._write_policy.mode == "read_write" and not cut:
                    self.flush()
            finally:
                self._closed = True
                self._release()
                self._writer_finalizer.detach()  # released: nothing left for the automatic path

    def __enter__(self) -> "MemoryV4":
        self._ensure_open()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @contextmanager
    def _pure_read(self):
        """4.5.0 (Lot 3, Codex r1 B6): a read-only call, under the engine's lock. Loading the encoder meanwhile (an
        engine opened with a deferred encoder) encodes the corpus texts missing from the SQLite vector cache: those
        vectors serve the read and wait in memory, the next mutation stores them (``SQLiteEmbeddings.deferred``)."""
        self._pure_read_depth += 1
        try:
            yield
        finally:
            self._pure_read_depth -= 1

    @contextmanager
    def _one_now(self):
        """One instant for a whole call (the outermost one sets it); the engine's lock is held."""
        previous = self._call_now
        self._call_now = time.time() if previous is None else previous
        try:
            yield self._call_now
        finally:
            self._call_now = previous

    def execute_request(self, operation: str, scope: str, payload: dict, request_id: str | None,
                        action, *, raw_args_sha256=None, validate=None) -> dict:
        """Serialize the whole MCP handler, including direct block/store access.

        ``validate(now)`` (4.5.0) may refuse the call by raising: it runs AFTER the lookup of the receipt, so that an
        accepted request still replays, and BEFORE any reservation or write, so that the ``request_id`` stays free.
        ``now`` is then the one of the whole call: a slow write never judges the same fact at a later instant."""
        if validate is not None:
            judge, validate = validate, lambda: judge(self._call_now)
        with self._lock, self._one_now() if validate is not None else nullcontext(), self._one_creation_clock():
            self._ensure_open()
            if operation in READ_OPERATIONS:
                # 4.5.0 (Lot 3): a read is a read in every mode and on both backends: no transaction, no receipt (a
                # ``request_id`` is not recorded: the read runs again), no metadata, no item version. The lock makes
                # it see the store between two mutations; what it counts waits in memory (``Store.touch``), and so do
                # the vectors that loading the encoder computes (``_pure_read``).
                with self._pure_read():
                    return action()
            if operation in {"memory_consolidate", "memory_compact"}:
                dry_run = payload.get("dry_run", True)
                self.require_maintenance(dry_run)
                if dry_run:
                    # Preview is read-only: no pending/completed receipt or SQLite transaction.
                    with self._pure_read():
                        return action()
            self.require_writes()
            attestation = ({"raw_args_sha256": raw_args_sha256,
                            "store_instance_id": self.store.meta["store_instance_id"]}
                           if raw_args_sha256 is not None else None)
            if self.config.store_backend == "sqlite_s1":
                return self._sql_mutation(operation, payload, action, scope=scope, request_id=request_id,
                                          attestation=attestation, validate=validate)
            if request_id is None:
                if validate is not None:
                    validate()
                return action()
            return self.requests.execute(scope, request_id, operation, payload, action,
                                         lambda: sync_sources(self.data_dir), attestation=attestation,
                                         validate=validate)

    def _sql_mutation(self, operation, payload, action, *, scope="__engine_internal__", request_id=None,
                      attestation=None, validate=None):
        """One outer BEGIN IMMEDIATE, sources + final receipt, then acknowledgement.

        Nested facade/handler/block mutations join the same transaction. Low-level
        Store calls alone are not a public engine acknowledgement boundary.
        """
        with self._lock:
            self._ensure_open()
            self.require_writes()
            if self._mutation_depth:
                try:
                    if request_id is not None:
                        raise RuntimeError("Nested explicit requests are unsupported")
                    return action()
                except BaseException:
                    self._mutation_failed = True
                    raise
            if request_id is not None and (not isinstance(request_id, str) or not request_id):
                raise ValueError("request_id must be a nonempty string or None")
            from .sqlite_engine import snapshot
            payload = snapshot(payload)
            implicit = request_id is None
            request_id = uuid.uuid4().hex if request_id is None else request_id
            found, previous = self.requests.lookup(scope, request_id, operation, payload)
            if found:
                return previous
            if validate is not None:
                validate()
            self._mutation_depth += 1
            self._mutation_failed = False
            try:
                with self.store.transaction():
                    from .changes import cut, record
                    before_changes = cut(self.store)
                    result = action()
                    if self._mutation_failed:
                        raise RuntimeError("Nested mutation failed; whole request must roll back")
                    self._flush_sql_sources()
                    record(self, operation, payload, result, before_changes)
                    # This is the final source write; COMMIT must precede return.
                    self.requests.complete(scope, request_id, operation, payload, result, implicit=implicit, attestation=attestation)
                if getattr(self, "_embedding_cache", None) is not None:
                    self._embedding_cache.committed()
                return result
            except BaseException:
                if getattr(self, "_embedding_cache", None) is not None:
                    self._embedding_cache.rolled_back()     # the vectors of the reads wait for the next mutation
                if not self.store._poisoned:
                    try:
                        self.store.load()
                        self.store.load_chunk_map()
                        self.blocks.load()
                        self.requests.load()
                        self.last_consolidated = self.store.meta.get("last_consolidated")
                        self._rebuild_sql_indexes()
                    except BaseException:
                        self._index_error = True
                        # 4.2.0 (D7): types and frames only, never an exception message (chained ones included).
                        import sys as _sys
                        from .logsafe import exception_summary
                        logger.error("SQLite rollback source/index reload failed; engine disabled: %s",
                                     exception_summary(_sys.exc_info()[1]))
                raise
            finally:
                self._mutation_depth -= 1

    def _flush_sql_sources(self):
        meta = dict(self.store.meta)
        meta['version'] = _package_version()
        if self._retrieval_ready and not self._lexical:
            meta.update(embed_model=self.config.embed_model, dim=self.embedder.dim)
        # Cold task/CAS mutations preserve prior vectors/profile/model metadata.
        if self.last_consolidated is not None:
            meta["last_consolidated"] = self.last_consolidated
        self.store.save_meta(meta)
        self.store.flush_access()
        if not self._lexical:  # no vector, hence no chunk map row, in the lexical profile
            self.store.save_chunk_map()
        if getattr(self, "_embedding_cache", None) is not None:
            self._embedding_cache.save_deferred()   # 4.5.0 (Lot 3): the vectors encoded during reads

    def _rebuild_sql_indexes(self):
        """Rebuild indexes, reusing fingerprint-checked corpus embeddings."""
        self.facet_index = FacetIndex()
        if self._lexical:
            # Sources, BM25, entities and facets only: nothing is re-encoded, no vector is touched.
            self._rebuild_bm25_entities()
        elif not self._retrieval_ready and not self._retrieval_initializing:
            self._rebuild_bm25_entities()
            return
        else:
            self._reembed_all()
            self._rebuild_bm25_entities()
            self.store.meta["embed_compute_profile"] = self._compute_profile()
        if getattr(self, "retriever", None) is not None:
            self.retriever.vector_index = self.vector_index
            self.retriever.bm25 = self.bm25
            self.retriever.entities = self.entities
            self.retriever.facet_index = self.facet_index
            self.retriever._nbr_cache = None
            self.retriever._nbr_cache_n = -1
            self.retriever._span_cache = None
            self.retriever._span_cache_n = -1
            self.retriever._chunk_cache = None
            self.retriever._chunk_cache_n = -1

    def _encode_index_texts(self, texts):
        checkpoint()
        if self.config.store_backend != "sqlite_s1":
            return self.embedder.encode(texts)
        profile = self._vector_cache_profile(self.embedder, self._compute_profile())
        return self._embedding_cache.encode(texts, self._encode_missing, self.embedder.dim, profile,
                                            reverify=not onnx_embed.reused_across_sessions(profile["attestation"]),
                                            persist=not self._pure_read_depth)

    def _vector_cache_profile(self, embedder, attestation) -> dict:
        profile = {"model": self.config.embed_model, "dim": embedder.dim,
                   "max_seq_length": self.config.embed_max_seq_length,
                   "batch_size": self.config.embed_batch_size,
                   "device": getattr(embedder, "device", "hash"),
                   "cache_schema": 2, "namespace": self.config.sqlite_embedding_namespace}
        if self.config.embed_dtype != "native":
            profile["dtype"] = self.config.embed_dtype
        profile["attestation"] = attestation
        return profile

    def _compute_profile(self):
        if self._lexical:
            return None  # encoder absent by profile
        if not self._retrieval_ready and not self._retrieval_initializing:
            old = self.store.meta.get('embed_compute_profile')
            return dict(old) if isinstance(old, dict) else None
        if not hasattr(self, "_attested_encoding_profile"):
            self._attested_encoding_profile = self._attest_encoder(self.embedder)
        return dict(self._attested_encoding_profile)

    def _attest_encoder(self, embedder) -> dict:
        profile = {"device": getattr(embedder, "device", "hash"),
                   "dtype": self.config.embed_dtype,
                   "batch_size": self.config.embed_batch_size,
                   "max_seq_length": self.config.embed_max_seq_length}
        attest = getattr(embedder, "encoding_profile", None)
        if attest is not None:
            profile.update(attest())
            if profile.get("model_revision") is None:
                # Unknown weights cannot justify reuse across processes.
                # Keep one stable namespace within this engine/rollback.
                profile["unattested_revision_nonce"] = uuid.uuid4().hex
        else:
            profile.update(parameter_dtypes=["hash-float32"], parameter_devices=["hash"],
                           model_revision="hash-v1")
        return profile

    # ------------------------------------------------------------- startup
    def _init_indexes(self) -> None:
        if self.config.store_backend == "sqlite_s1":
            self._rebuild_sql_indexes()
            return
        dim = self.embedder.dim
        stored_model = self.store.meta.get("embed_model")
        stored_dim = self.store.meta.get("dim")
        need_reembed = stored_model is not None and stored_model != self.config.embed_model
        compute_profile = self._compute_profile()
        old_profile = self.store.meta.get("embed_compute_profile")
        if old_profile != compute_profile:
            # Even native precision cannot attest the backend of a legacy
            # cache. Rebuild once before serving queries; never adopt unknown
            # vectors by simply stamping the new configuration on their meta.
            need_reembed = True
        if not onnx_embed.reused_across_sessions(compute_profile):
            need_reembed = True  # 4.5.0 (Lot 6): stored ONNX vectors come from another process, never served again
        if stored_dim is not None and stored_dim != dim:
            need_reembed = True

        self.bm25 = BM25Index.load(self._bm25_path) if self._bm25_path.exists() else BM25Index()
        self.entities = (
            EntityIndex.load(self._entities_path) if self._entities_path.exists() else EntityIndex()
        )

        self.vector_index = VectorIndex(dim)
        ids, vecs = self.store.load_embeddings()
        if ids is not None and vecs is not None:
            # A1 (adversarial review, 2026-09-12): a corrupt/stale embedding
            # cache -- id count != vector row count (e.g. a hand-edited
            # ids.json), or vector dim != the current embedder's dim -- used
            # to reach faiss's `add_with_ids` as a shape AssertionError,
            # bricking the store on every future load. Detect it here and
            # fall back to a full re-embed instead of crashing.
            if len(ids) != vecs.shape[0] or (vecs.shape[0] and vecs.shape[1] != dim):
                logger.warning(
                    "embedding cache corrupt (%d ids, vecs shape %s, expected dim %d): forcing full re-embed",
                    len(ids), tuple(vecs.shape), dim,
                )
                need_reembed = True
                ids, vecs = None, None

        if need_reembed or ids is None:
            self._reembed_all()
        elif ids:
            self.vector_index.add(ids, vecs)

        profile = {"profile": self.config.bm25_profile,
                   "stemming": self.config.use_stemming, "keywords": self.config.index_keywords}
        if self.store.meta.get("bm25_profile") != profile:
            # Only rebuild lexical derived state. Never re-encode embeddings
            # when lexical settings change or when upgrading an old cache.
            self.bm25 = BM25Index()
        self._reconcile_indexes()
        self.store.meta["bm25_profile"] = profile

        self.store.meta["embed_model"] = self.config.embed_model
        self.store.meta["embed_compute_profile"] = compute_profile
        self.store.meta["dim"] = dim
        self.store.meta["version"] = _package_version()

    def _reconcile_indexes(self) -> None:
        """A1 (adversarial review, 2026-09-12): after loading whatever was
        on disk, make every index (vector/bm25/entity) exactly match the
        live (non-deleted) item set -- silently and deterministically,
        never a crash. Covers: an item appended to ``items.jsonl`` but
        never flushed (live in the store, absent from the index caches); a
        truncated last JSONL line leaving an orphan index entry for an id no
        longer in the store; a soft-deleted item (``deleted=True``, e.g. from
        an older session before :meth:`forget` existed) whose index entries
        were never dropped.
        """
        live_items = {it.id: it for it in each(self._live())}
        live_ids = set(live_items)
        chunk_owner = self.store.chunk_owner

        # ---- vector index: drop stale entries, embed+add missing ones ----
        indexed_ids = set() if self._lexical else set(self.vector_index.ids())
        stale_vec_ids = [sid for sid in each(indexed_ids) if chunk_owner.get(sid, sid) not in live_ids]
        if stale_vec_ids:
            self.vector_index.remove(stale_vec_ids)
            indexed_ids -= set(stale_vec_ids)
            for sid in each(stale_vec_ids):
                self.store.chunk_owner.pop(sid, None)
        represented = {chunk_owner.get(sid, sid) for sid in each(indexed_ids)}
        missing_ids = [] if self._lexical else [iid for iid in each(live_ids) if iid not in represented]
        if missing_ids:
            missing_items = [live_items[iid] for iid in each(missing_ids)]
            texts = [index_text(it, self.config) for it in each(missing_items)]
            vecs = self._encode_index_texts(texts)
            self.vector_index.add(missing_ids, vecs)
            self._add_chunk_vectors(missing_items)

        # ---- bm25: drop stale docs, add missing ones ----
        for doc_id in each([d for d in each(self.bm25.doc_len) if d not in live_ids]):
            self.bm25.remove(doc_id)
        for iid, it in each(live_items.items()):
            if iid not in self.bm25.doc_len:
                self.bm25.add(iid, lexical_index_tokens(it, self.config))

        # ---- entities: drop stale docs, add missing ones ----
        for doc_id in each([d for d in each(self.entities.doc_entities) if d not in live_ids]):
            self.entities.remove(doc_id)
        for iid, it in each(live_items.items()):
            if iid not in self.entities.doc_entities:
                self.entities.add(iid, it.entities)

        # ---- facets: drop stale entries, add missing ones ----
        for doc_id in each([d for d in each(self.facet_index.ids()) if d not in live_ids]):
            self.facet_index.remove(doc_id)
        for iid, it in each(live_items.items()):
            if iid not in self.facet_index.ids():
                self.facet_index.add(it)

    def _reembed_all(self) -> None:
        items = self._live()
        self.vector_index = VectorIndex(self.embedder.dim)
        self.store.chunk_owner = {}
        if not items:
            return
        texts = [index_text(it, self.config) for it in each(items)]
        vecs = self._encode_index_texts(texts)
        self.vector_index.add([it.id for it in each(items)], vecs)
        self._add_chunk_vectors(items)

    def _add_chunk_vectors(self, items: list[MemoryItem]) -> None:
        """E1 multi_vector: index extra overlapping chunk-vectors per item.

        A whole-item "representative" vector is always added under ``item.id``
        (by the caller) so every existing consumer of
        ``vector_index.get_one(item_id)`` (dedup, supersession, MMR,
        consolidate.py) keeps working unchanged; this adds *additional*
        vectors under ``f"{item.id}::{chunk_idx}"`` purely for dense search,
        which max-pools chunk scores back to their owning item id (see
        ``retrieval.HybridRetriever._dense_candidates``). No-op unless
        ``config.multi_vector`` is set.
        """
        chunk_ids, chunk_texts, owners = self._chunk_rows(items)
        if not chunk_ids:
            return
        vecs = self._encode_index_texts(chunk_texts)
        self.vector_index.add(chunk_ids, vecs)
        for cid, owner in each(zip(chunk_ids, owners)):
            self.store.chunk_owner[cid] = owner

    def _chunk_rows(self, items: list[MemoryItem]) -> tuple[list[str], list[str], list[str]]:
        """The extra chunk vectors of ``items``: their ids, their texts, their owners (none without multi_vector)."""
        chunk_ids: list[str] = []
        chunk_texts: list[str] = []
        owners: list[str] = []
        for it in each(items if self.config.multi_vector else ()):
            chunks = chunk_text(
                it.text, max_tokens=self.config.chunk_tokens, overlap=self.config.chunk_overlap
            )
            if len(chunks) <= 1:
                continue  # single chunk == the representative vector already covers it
            header = contextual_header(it)
            for ci, chunk in enumerate(chunks):
                chunk_ids.append(f"{it.id}::{ci}")
                chunk_texts.append(f"{header}\n{chunk}")
                owners.append(it.id)
        return chunk_ids, chunk_texts, owners

    def _rebuild_bm25_entities(self) -> None:
        self.bm25 = BM25Index()
        self.entities = EntityIndex()
        self.facet_index.rebuild(self._live())
        for it in each(self._live()):
            self.bm25.add(
                it.id, lexical_index_tokens(it, self.config)
            )
            self.entities.add(it.id, it.entities)

    # ------------------------------------------------------------ internals
    @contextmanager
    def _one_creation_clock(self):
        """4.5.0 (Lot 3, Codex r1 B2): one decision for a whole call (the outermost one), under the engine's lock: is
        the last creation date followed, or is it too far ahead of the clock (``_created``)? Taken once, at its first
        item, it holds for every item of the call, whatever the clock does meanwhile: their dates strictly increase."""
        if not self._creation_depth:
            self._creation_decided = False
        self._creation_depth += 1
        try:
            yield
        finally:
            self._creation_depth -= 1

    def _created(self, now: float) -> float:
        """4.5.0 (Lot 3): the creation time of a new item, strictly later than that of every item of the store (by a
        microsecond at least). The items of one call, the messages of one conversation, keep their order in
        ``store.item_order`` after a restart, ``VACUUM`` or a purge, on both backends; a clock that goes back a little
        changes nothing. A date more than ``FUTURE_CREATION_S`` ahead of the clock (written once by a clock that was
        ahead) is not followed: the call starts again from the clock. That choice is made once per call
        (``_one_creation_clock``), so the items of one call still keep their order."""
        last = getattr(self, "_last_created", None)
        if not self._creation_decided:
            if last is None:
                last = max((created for it in self.store.all() if isinstance(created := it.created_at, (int, float))
                            and not isinstance(created, bool)), default=-math.inf)
            if last - now > FUTURE_CREATION_S:
                last = -math.inf
            self._creation_decided = True
        created = now if now > last else max(last + 1e-6, math.nextafter(last, math.inf))
        self._last_created = created
        return created

    def _build_items(self, specs: list[dict], kind: str) -> list[MemoryItem]:
        with self._one_creation_clock():    # 4.5.0 (Lot 3): one decision for the items of this call (``_created``)
            now = time.time()
            items: list[MemoryItem] = []
            seen_ids: set[str] = set()
            for spec in specs:
                text = spec["text"]
                item_id = spec.get("item_id") or uuid.uuid4().hex
                if item_id in seen_ids:
                    # A4 (adversarial review, 2026-09-12): a duplicate item_id
                    # WITHIN this one batch (e.g. add_episodes_bulk called with a
                    # log replaying a duplicated line) used to build 2 MemoryItems
                    # for the same id -- the store dict silently kept only the
                    # last one, but both got embedded/indexed, so
                    # VectorIndex.ntotal (and bm25/entity doc counts) drifted
                    # above the true stored-item count. First occurrence wins;
                    # later duplicates are silently skipped (caller-visible via a
                    # shorter returned items list, e.g. migrate_v3's "skipped").
                    continue
                if item_id in self.store.items:
                    raise ValueError(f"duplicate item id: {item_id}")
                seen_ids.add(item_id)
                event_time = spec.get("event_time")
                event_time = float(event_time) if event_time is not None else now
                entities = spec.get("entities")
                if entities is None:
                    entities = extract_entities(text)
                valid_from = spec.get("valid_from")
                if valid_from is None:
                    valid_from = event_time
                item = MemoryItem(
                    id=item_id,
                    kind=kind,
                    text=text,
                    role=spec.get("role", "user" if kind == "episode" else "system"),
                    project=spec.get("project", "default"),
                    source=spec.get("source", "chat_save"),
                    doc_ref=spec.get("doc_ref"),
                    parent_ids=list(spec.get("parent_ids") or []),
                    created_at=self._created(now),
                    event_time=event_time,
                    valid_from=valid_from,
                    valid_until=spec.get("valid_until"),
                    entities=list(entities),
                    tags=list(spec.get("tags") or []),
                    keywords=list(spec.get("keywords") or []),
                    facets=normalize_facets(spec.get("facets") or []),
                    identity=spec.get("identity"),
                    # 4.4.0 (K2): already canonical (code_anchors.normalize at the entry of add_facts); never indexed.
                    code_anchors=[dict(anchor) for anchor in spec.get("code_anchors") or []],
                    replaces=list(spec.get("replaces") or []),
                    importance=float(spec.get("importance", 0.5)),
                    confidence=float(spec.get("confidence", 1.0)),
                    hash=text_hash(text),
                )
                items.append(item)
            return items

    def _index_items(self, items: list[MemoryItem], vecs: np.ndarray | None = None) -> None:
        """Embed (unless ``vecs`` is already provided) and index ``items``.

        A3 (adversarial review, 2026-09-12): ``add_facts`` computes its
        dedup probe vector with the exact header this method would embed
        with anyway; passing it in via ``vecs`` avoids encoding the same
        text twice. Every other caller leaves ``vecs=None`` and this
        encodes ``items`` itself, unchanged from before.
        """
        if not items:
            return
        if not self._lexical:  # the lexical profile indexes BM25, entities and facets only
            if vecs is None:
                texts = [index_text(it, self.config) for it in items]
                vecs = self._encode_index_texts(texts)
            ids = [it.id for it in items]
            self.vector_index.add(ids, vecs)
            self._add_chunk_vectors(items)
        for it in items:
            self.bm25.add(
                it.id, lexical_index_tokens(it, self.config)
            )
            self.entities.add(it.id, it.entities)
            self.facet_index.add(it)
        self.store.append_many(items)

    # --------------------------------------------------------------- writes
    @_requires_open
    @_atomic_mutation
    def add_episode(
        self,
        text: str,
        role: str = "user",
        project: str = "default",
        event_time: float | None = None,
        entities: list[str] | None = None,
        tags: list[str] | None = None,
        importance: float = 0.5,
        item_id: str | None = None,
        source: str = "chat_save",
        doc_ref: str | None = None,
        keywords: list[str] | None = None,
        facets: list[dict] | None = None,
    ) -> MemoryItem:
        with self._lock:
            items = self._build_items(
                [
                    {
                        "text": text,
                        "role": role,
                        "project": project,
                        "event_time": event_time,
                        "entities": entities,
                        "tags": tags,
                        "importance": importance,
                        "item_id": item_id,
                        "source": source,
                        "doc_ref": doc_ref,
                        "keywords": keywords,
                        "facets": facets,
                    }
                ],
                kind="episode",
            )
            self._index_items(items)
            return items[0]

    @_requires_open
    @_atomic_mutation
    def add_episodes_bulk(self, episodes: list[dict]) -> list[MemoryItem]:
        with self._lock:
            items = self._build_items(episodes, kind="episode")
            self._index_items(items)
            return items

    def _find_duplicate(self, item: MemoryItem, pending=()) -> str | None:
        """Cosine similarity never proves duplicate identity.

        An identity names a property, not its value: differing values must reach
        explicit replacement logic. Equal normalized text is required for all kinds.
        """
        for it in chain(self.store.all(include_deleted=False), pending):
            if duplicate_compatible(it, item) and equivalent_assertions(it, item):
                return it.id
        return None

    @_requires_open
    @_atomic_mutation
    def add_facts(
        self,
        facts: list[dict],
        project: str = "default",
        parent_ids: list[str] | None = None,
        event_time: float | None = None,
        source: str = "client",
        *, mode=None, reason=None, expected_revisions=None, confirmed_impacts=None,
        preview_digest=None, request_id=None, client_provenance=None, _context=None,
    ) -> dict:
        from . import corrections as corr
        with self._lock, self._one_now() as now:
            if mode not in (None, 'preview', 'apply'):
                raise corr.CorrectionError('invalid_input')
            is_compensation = any(f.get('compensates') is not None for f in facts)
            if is_compensation and self.config.store_backend != 'sqlite_s1':
                raise corr.CorrectionError('backend_unsupported')
            verified = corr.controlled(mode, expected_revisions, confirmed_impacts, preview_digest)
            if is_compensation and not verified:
                raise corr.CorrectionError('compensation_preview_required')
            if verified and self.config.store_backend != 'sqlite_s1':
                raise corr.CorrectionError('backend_unsupported')
            if verified and mode != 'preview':
                corr.precheck(self.store, expected_revisions, project)
            normalized = normalize_client_facts(facts)  # Validate the complete batch before writes.
            refuse_empty_windows(facts, event_time, now)
            for raw in facts:  # 4.4.0 (K1): the anchors of the whole batch too (strict), before any plan or write.
                anchors_mod.normalize(raw.get("code_anchors") if isinstance(raw, dict) else None)
            potential = any(n.get('replaces') or (n.get('identity') or {}).get('cardinality') == 'single' for n in normalized)
            plan = None
            if verified or potential:
                try:
                    plan = corr.prepare(self, facts, project, parent_ids, event_time, source, reason, _context)
                except corr.CorrectionError:
                    if verified:
                        raise
                    # Legacy JSONL keeps its prior partial-error semantics; no
                    # verified promise is inferred from an unplannable batch.
                if mode == 'preview':
                    return plan
                if plan is not None:
                    corr.guard(plan, verified=verified, reason=reason, expected_revisions=expected_revisions,
                               confirmed_impacts=confirmed_impacts, preview_digest=preview_digest, request_id=request_id)
                    if verified:
                        facts = plan['prepared_facts']
                        normalized = normalize_client_facts(facts)
            self.ensure_retrieval()
            result = self._add_normalized_facts(normalized, facts, project, parent_ids, event_time, source,
                                                reason, corr.actor(client_provenance), verified)
            if not verified and len(result.get('impacts', [])) > 3:
                details = {k: result[k] for k in ('impacts', 'changed_by', 'notices') if k in result}
                if self.config.store_backend == 'sqlite_s1':
                    details['planned_impacts'] = details.pop('impacts')
                raise corr.CorrectionError('impacts_confirmation_required', outcome='uncertain' if self.config.store_backend == 'jsonl' else 'not_started',
                                           details=details)
            if verified and plan is not None:
                actual = [(i['target_id'], i['successor_id']) for i in result.get('impacts', [])]
                expected = [(i['target_id'], i['successor_id']) for i in plan['impacts']]
                if actual != expected:
                    raise RuntimeError('Correction plan changed during application; transaction must roll back')
            if verified:
                result['superseded'] = [list(pair) for pair in result['superseded']]
            return result

    def _add_normalized_facts(self, normalized, facts, project, parent_ids, event_time, source, reason, changed_by, verified):
        from . import corrections as corr
        with self._lock:
            impacts = []
            audits = []
            for nf, raw in zip(normalized, facts):
                if raw.get('compensates') is not None:
                    nf['compensates'] = raw['compensates']
            # Existing batching/embedding path is preserved for ordinary ADD-only writes.
            # `normalize_client_facts` (extract.py) whitelists a fixed set of
            # output keys and doesn't know about `keywords` -- it always
            # returns exactly one normalized dict per input dict, in order
            # (raises before appending anything for an invalid fact, never a
            # partial list), so re-attaching `keywords` by position here is
            # safe and keeps extract.py untouched.
            for nf, raw in zip(normalized, facts):
                kw = raw.get("keywords") if isinstance(raw, dict) else None
                if kw:
                    nf["keywords"] = list(kw)
                fac = raw.get("facets") if isinstance(raw, dict) else None
                if fac:
                    nf["facets"] = fac
                # 4.4.0 (K2): the anchors, canonical, re-attached the same way (absent when empty).
                anchors = anchors_mod.normalize(raw.get("code_anchors")) if isinstance(raw, dict) else []
                if anchors:
                    nf["code_anchors"] = anchors

            added: list[str] = []
            deduped: list[str] = []
            superseded: list[tuple[str, str]] = []
            pending: list[MemoryItem] = []
            # Keep allocation bounded by the existing encoder batch setting.
            # Updates are barriers: their validation/dedup must see preceding
            # writes and their replacement sweep must precede following writes.
            batch_size = max(1, self.config.embed_batch_size) if self.config.batch_facts else 1

            def flush_pending():
                if pending:
                    self._index_items(pending)
                    added.extend(it.id for it in pending)
                    pending.clear()

            try:
                for nf in normalized:
                    if nf.get("identity") or nf.get("replaces"):
                        flush_pending()
                    if nf.get("item_id") and any(it.id == nf["item_id"] for it in pending):
                        # Preserve duplicate-id failure semantics, including the
                        # preceding JSONL writes (SQLite rolls back the whole call).
                        flush_pending()
                    kind = nf.get("kind", "fact")
                    ev_time = nf.get("event_time")
                    if ev_time is None:
                        # 4.5.0: a window is written from the instant at which it was judged.
                        ev_time = (event_time if event_time is not None else
                                   time.time() if nf.get("valid_until") is None else self._call_now)

                    spec = dict(nf)
                    spec["item_id"] = nf.get("item_id")
                    spec["project"] = project
                    spec["parent_ids"] = list(dict.fromkeys([*(parent_ids or []), nf["compensates"]["restore_id"]])) if nf.get("compensates") else parent_ids
                    spec["event_time"] = ev_time
                    spec["source"] = source
                    try:
                        item = self._build_items([spec], kind=kind)[0]
                    except Exception:
                        flush_pending()
                        raise
                    validate_replacements(item, self.store)
                    duplicate_id = self._find_duplicate(item, pending)
                    if duplicate_id:
                        deduped.append(duplicate_id)
                        continue

                    if not item.identity and not item.replaces:
                        pending.append(item)
                        if len(pending) >= batch_size:
                            flush_pending()
                        continue

                    # Embeddings serve retrieval, never duplicate decisions. Reuse
                    # this vector for indexing rather than computing it twice.
                    if self._lexical:
                        self._index_items([item])
                    else:
                        probe_text = index_text(item, self.config)
                        vec = self._encode_index_texts([probe_text])[0]
                        self._index_items([item], vecs=np.asarray([vec]))
                    added.append(item.id)
                    if kind == "fact" and (item.replaces or
                                           (item.identity and item.identity["cardinality"] == "single")):
                        predicted, _ = corr.focus_impacts(self.store, item)
                        pairs = replacement_sweep(self.store, project=project, focus=item)
                        by_pair = {(i['target_id'], i['successor_id']): i for i in predicted}
                        step = [by_pair[pair] for pair in pairs]
                        superseded.extend(pairs)
                        impacts.extend(step)
                        if step:
                            item.correction = {'audit_id': corr.digest({'item_id': item.id, 'project': str(project), 'impacts': step, 'reason': reason, 'changed_by': changed_by}), 'reason': reason,
                                               'changed_by': changed_by, 'verified': verified, 'impacts': step}
                            if nf.get('compensates'):
                                item.correction['compensates'] = nf['compensates']
                            self.store.append(item)  # Same transaction, reconstructible B5 audit.
                            audits.append({'item_id': item.id, 'audit_id': item.correction['audit_id'],
                                           'verified': verified, **({'compensates': nf['compensates']} if nf.get('compensates') else {})})

                flush_pending()
                result = {"added": added, "deduped": deduped, "superseded": superseded}
                if impacts:
                    result.update(impacts=impacts, changed_by=changed_by, audits=audits,
                                  notices=[] if verified else ['correction_unverified'])
                return result

            except Exception as exc:
                if impacts and self.config.store_backend == 'jsonl':
                    raise corr.CorrectionError('legacy_partial', str(exc), outcome='uncertain',
                                               details={'impacts': impacts, 'changed_by': changed_by,
                                                        'notices': ['correction_unverified']}) from exc
                raise

    @_requires_open
    @_atomic_mutation
    def forget(self, item_id: str, reason: str = "", project: str | None = None) -> bool:
        """Soft-delete ``item_id`` (A5, additive façade method): marks it
        ``deleted=True`` in the store AND removes it from the vector/BM25/
        entity indexes immediately, so it stops consuming candidate slots in
        every retrieval signal right away instead of only after the next
        :meth:`consolidate` rebuild. Returns False if ``item_id`` is unknown
        or already deleted (idempotent no-op), True if it was just forgotten.
        Never a hard delete: the tombstone record is still appended to
        ``items.jsonl`` like any other mutation.
        """
        with self._lock:
            item = self.store.get(item_id)
            if item is None or item.deleted or (not matches(item.project, project)):
                return False
            item.deleted = True
            self.store.append(item)
            if not self._lexical:
                chunk_ids = [cid for cid, owner in self.store.chunk_owner.items() if owner == item_id]
                self.vector_index.remove([item_id, *chunk_ids])
                for cid in chunk_ids:
                    self.store.chunk_owner.pop(cid, None)
            self.bm25.remove(item_id)
            self.entities.remove(item_id)
            self.facet_index.remove(item_id)
            # 4.2.0 (D7): the id may be caller-chosen and the reason is caller data: neither is logged.
            logger.info("forget: one item marked deleted (id withheld; reason: %d characters)", len(reason or ""))
            return True

    @_requires_open
    @_atomic_mutation
    def add_document(
        self, name: str, text: str, project: str = "default", doc_ref: str | None = None
    ) -> dict:
        with self._lock:
            ref = doc_ref or name
            chunks = chunk_text(text, max_tokens=180, overlap=30)
            specs = [
                {
                    "text": chunk,
                    "role": "doc",
                    "project": project,
                    "doc_ref": ref,
                    "source": "ingest",
                    "tags": [name],
                }
                for chunk in chunks
            ]
            items = self._build_items(specs, kind="doc")
            self._index_items(items)
            return {"doc_ref": ref, "chunk_ids": [it.id for it in items], "chunks": len(items)}

    # -------------------------------------------------------------- reads
    @_requires_open
    def search(
        self,
        query: str,
        top_k: int = 10,
        at_time: float | None = None,
        kinds: list[str] | None = None,
        project: str | None = None,
        rerank: bool | None = None,
        queries: list[str] | None = None,
        hypotheses: list[str] | None = None,
        facets: list[dict] | None = None,
    ) -> list[SearchHit]:
        """`queries`/`hypotheses` (B, production port of `V4PlannedRetriever`'s
        RRF query-planning fusion, +0.075 R@10 on LoCoMo): when either is
        given (non-empty), search the original `query` AND every extra
        string, fuse with RRF (`HybridRetriever.search_multi`); otherwise
        (both omitted/empty, the default) this is byte-identical to the
        pre-existing single-query path.

        `facets` (C, production port of the facet channel, 2026-09-19):
        ``[{"subject", "predicate"}, ...]`` describing what the question is
        about. Routes through `search_multi` -- even with no `queries`/
        `hypotheses` -- ONLY when `config.facet_channel` is on AND the
        resulting facet pool (`HybridRetriever.facet_pool`) is non-empty;
        otherwise (flag off, no facets, or an empty pool) this call is
        byte-identical to omitting `facets` entirely.
        """
        with self._lock:
            facet_pool = self.retriever.facet_pool(facets, kinds=kinds, project=project, at_time=at_time)
            if queries or hypotheses or facet_pool:
                return self.retriever.search_multi(
                    query,
                    queries=queries,
                    hypotheses=hypotheses,
                    top_k=top_k,
                    at_time=at_time,
                    kinds=kinds,
                    project=project,
                    rerank=rerank,
                    facets=facets,
                )
            return self.retriever.search(
                query, top_k=top_k, at_time=at_time, kinds=kinds, project=project, rerank=rerank
            )

    @_requires_open
    def get_context(
        self,
        query: str,
        max_tokens: int = 1500,
        at_time: float | None = None,
        project: str | None = None,
        queries: list[str] | None = None,
        hypotheses: list[str] | None = None,
        facets: list[dict] | None = None,
        *, with_revisions: bool = False,
    ) -> str | dict:
        with self._lock:
            facet_pool = self.retriever.facet_pool(facets, project=project, at_time=at_time)
            if queries or hypotheses or facet_pool:
                hits = self.retriever.search_multi(
                    query,
                    queries=queries,
                    hypotheses=hypotheses,
                    top_k=self.config.candidates,
                    at_time=at_time,
                    project=project,
                    facets=facets,
                )
            else:
                hits = self.retriever.search(
                    query, top_k=self.config.candidates, at_time=at_time, project=project
                )
            # Policy lex-4.1.0-v1: MMR over an EMPTY vector map (diversity 0, relevance order).
            vectors = {} if self._lexical else {
                h.item.id: v for h in hits if (v := self.vector_index.get_one(h.item.id)) is not None}
            diversified = mmr(hits, vectors, lambda_=0.7, k=len(hits))
            return self._render_hits(diversified, max_tokens, with_revisions=with_revisions)

    def _render_hits(self, hits: list[SearchHit], max_tokens: int, *, with_revisions=False) -> str | dict:
        budget_chars = max_tokens * 4
        lines: list[str] = []
        references = []
        total = 0
        for h in hits:
            tag = f"[{h.item.kind}|{date_str(h.item.event_time)}|{h.item.project}]"
            line = f"{tag} {h.item.text}"
            if lines and total + len(line) + 1 > budget_chars:
                break
            lines.append(line)
            if with_revisions and h.item.kind == 'fact':
                from .corrections import revision
                references.append({'id': h.item.id, 'kind': 'fact', 'revision': revision(h.item, self.store), 'span': [total, total + len(line)]})
            total += len(line) + 1
        text = "\n".join(lines)
        return {'context': text, 'n_items': len([line for line in text.split('\n') if line.strip()]), 'references': references, 'offset_basis': 'unicode code points in context'} if with_revisions else text

    def _is_pending(self, item: MemoryItem) -> bool:
        if "todo" in item.tags or "pending" in item.tags:
            return True
        return bool(_PENDING_RE.search(item.text))

    @_requires_open
    def session_brief(
        self,
        focus_query: str | None = None,
        max_tokens: int = 3000,
        project: str | None = None,
        queries: list[str] | None = None,
        hypotheses: list[str] | None = None,
    ) -> dict:
        with self._lock:
            now = time.time()
            live = [
                it for it in self.store.all(include_deleted=False) if matches(it.project, project)
                and is_valid_at(it, now) and not (it.invalidated_by and it.valid_until is None)
                and "sensitive" not in it.tags
            ]

            episodes = sorted(
                (it for it in live if it.kind == "episode"), key=lambda it: it.event_time, reverse=True
            )
            recent_episodes = episodes[:8]

            def fact_score(it: MemoryItem) -> float:
                age_days = max(0.0, (now - it.event_time) / 86400.0)
                rec = recency_weight(age_days, self.config.half_life_days("fact"))
                return it.importance * (0.5 + 0.5 * rec)

            facts = [it for it in live if it.kind == "fact" and is_valid_at(it, now)]
            facts.sort(key=fact_score, reverse=True)
            key_facts = facts[:12]

            procedures = [it for it in live if it.kind == "procedure"][:6]

            focus_hits: list[SearchHit] = []
            if focus_query and self._retrieval_ready:
                if queries or hypotheses:
                    focus_hits = self.retriever.search_multi(
                        focus_query, queries=queries, hypotheses=hypotheses, top_k=8, project=project
                    )
                else:
                    focus_hits = self.retriever.search(focus_query, top_k=8, project=project)

            pending = [it for it in live if self._is_pending(it)][:6]

            live_ids = {it.id for it in live}
            focus_hits = [hit for hit in focus_hits if hit.item.id in live_ids]
            sections: dict = {
                "blocks": self.blocks.all(project=project),
                # 4.4.0 (D17): the brief's composition is unchanged, anchors are never part of it.
                "recent_episodes": [it.to_dict(with_anchors=False) for it in recent_episodes],
                "key_facts": [it.to_dict(with_anchors=False) for it in key_facts],
                "procedures": [it.to_dict(with_anchors=False) for it in procedures],
                "focus": [h.item.to_dict(with_anchors=False) for h in focus_hits],
                "pending": [it.to_dict(with_anchors=False) for it in pending],
                "stats": self.status(project=project),
            }
            sections["text"] = self._render_brief(sections, max_tokens)
            return sections

    def _render_brief(self, sections: dict, max_tokens: int) -> str:
        budget = max_tokens * 4
        parts: list[str] = []

        def add(title: str, lines: list[str]) -> bool:
            block = f"## {title}\n" + "\n".join(lines) if lines else f"## {title}\n(none)"
            current = "\n\n".join(parts)
            if current and len(current) + len(block) + 2 > budget:
                return False
            parts.append(block)
            return True

        block_lines = [f"[{name}] {text}" for name, text in sections["blocks"].items() if text]
        add("Core blocks", block_lines)
        add(
            "Recent episodes",
            [
                f"[{date_str(e['event_time'])}|{e['project']}] {e['text']}"
                for e in sections["recent_episodes"]
            ],
        )
        add(
            "Key facts",
            [f"[{date_str(f['event_time'])}|{f['project']}] {f['text']}" for f in sections["key_facts"]],
        )
        add("Procedures", [f"[{p['project']}] {p['text']}" for p in sections["procedures"]])
        add("Focus", [f"[{date_str(fo['event_time'])}] {fo['text']}" for fo in sections["focus"]])
        add("Pending", [f"[{date_str(p['event_time'])}] {p['text']}" for p in sections["pending"]])
        return "\n\n".join(parts)

    # ------------------------------------------------------------ upkeep
    @_requires_open
    def consolidate(self, dry_run: bool = True, project: str | None = None) -> dict:
        self.require_maintenance(dry_run)
        if dry_run or self.config.store_backend != "sqlite_s1":
            return self._consolidate(dry_run, project)
        return self._sql_mutation("consolidate", {"dry_run": False, "project": project},
                                  lambda: self._consolidate(False, project))

    def require_maintenance(self, dry_run: bool) -> None:
        if not dry_run:
            self.require_writes()
        self._maintenance_policy.require(dry_run)

    def require_writes(self) -> None:
        self._write_policy.require()

    def write_status(self) -> dict:
        return self._write_policy.status()

    def maintenance_status(self) -> dict:
        return self._maintenance_policy.status()

    def _consolidate(self, dry_run: bool, project: str | None) -> dict:
        with self._lock:
            deduped = consolidate_mod.dedup_sweep(
                self.store, self.vector_index, self.config, dry_run, project=project)
            superseded = consolidate_mod.supersede_sweep(
                self.store, self.vector_index, self.config, dry_run, project=project)
            decayed = consolidate_mod.decay(self.store, self.config, time.time(), dry_run, project=project)
            # Only cluster proposals read vectors: explicit partial result in the lexical profile.
            proposals = [] if self._lexical else consolidate_mod.summary_proposals(
                self.store, self.vector_index, project=project)

            if not dry_run and (deduped or superseded):
                self._reconcile_indexes()

            if not dry_run:
                self.last_consolidated = time.time()
                self.store.meta["last_consolidated"] = self.last_consolidated
                self.store.meta.setdefault("last_consolidated_by_project", {})[project or "*"] = (
                    self.last_consolidated)

            result = {
                "deduped": len(deduped),
                "deduped_pairs": deduped,
                "superseded": len(superseded),
                "superseded_pairs": superseded,
                "decayed": decayed,
                "summary_proposals": proposals,
            }
            if self._lexical:
                result["summary_proposals_status"] = "unavailable_in_lexical_profile"
            return result

    @_requires_open
    def status(self, project: str | None = None) -> dict:
        items = [it for it in self.store.all(False) if matches(it.project, project)]
        ids = {it.id for it in items}
        counts: dict[str, int] = {}
        for it in items:
            counts[it.kind] = counts.get(it.kind, 0) + 1
        vector_count = 0 if self._lexical else sum(
            self.store.chunk_owner.get(vid, vid) in ids for vid in self.vector_index.ids())
        entity_terms = len({entity for it in items for entity in self.entities.doc_entities.get(it.id, [])})
        result = {
            "counts": counts,
            "total": sum(counts.values()),
            "embed_model": None if self._lexical else getattr(self.embedder, "model_name", self.config.embed_model),
            "dim": None if self._lexical else (
                self.embedder.dim if self._retrieval_ready else self.store.meta.get("dim")),
            "retrieval_ready": self._retrieval_ready,
            "encoding_profile": self._compute_profile(),
            "data_dir": str(self.data_dir),
            "bm25_docs": sum(iid in ids for iid in self.bm25.doc_len),
            "entity_terms": entity_terms,
            "vector_count": vector_count,
            "last_consolidated": (self.last_consolidated if project is None else
                                  self.store.meta.get("last_consolidated_by_project", {}).get(project)),
        }
        if self._lexical:
            result["retrieval_profile"] = dict(LEXICAL_MARKER)
        if self.config.store_backend == "sqlite_s1":
            from .sqlite_stats import receipt_statistics
            result["receipts"] = receipt_statistics(self.store._connection, self.store.db_path)
            from .changes import statistics
            result["change_journal"] = statistics(self.store._connection)
        return result

    @_requires_open
    @_atomic_mutation
    def flush(self) -> None:
        with self._lock:
            if self.config.store_backend == "sqlite_s1":
                # The outer transaction flushes SQL sources exactly once.
                return
            ids, vecs = self.vector_index.export()
            self.store.save_embeddings(ids, vecs)
            self.store.save_chunk_map()
            self.bm25.save(self._bm25_path)
            self.entities.save(self._entities_path)
            meta = dict(self.store.meta)
            meta["embed_model"] = self.config.embed_model
            meta["dim"] = self.embedder.dim
            meta["version"] = _package_version()
            if self.last_consolidated is not None:
                meta["last_consolidated"] = self.last_consolidated
            self.store.save_meta(meta)
            self.store.flush_access()

    @_requires_open
    @_atomic_mutation
    def migrate_v3(self, log_path: str, *, expected_sha256: str | None = None) -> dict:
        """Migrate a v3 conversation log. ``expected_sha256`` (4.4.0, the server after its secret scan): see
        :func:`~memory_os_v4.migrate.read_v3_log`; a log that is not the scanned one is refused before any write."""
        with self._lock:
            episode_specs, summary_specs, skipped = read_v3_log(log_path, self.store.items,
                                                                expected_sha256=expected_sha256)

            n_episodes = 0
            if episode_specs:
                added_items = self.add_episodes_bulk(episode_specs)
                n_episodes = len(added_items)
                # A4: a duplicated log line can still slip 2 identical specs
                # (same deterministic id) past read_v3_log's own idempotence
                # check WITHIN one run (that check only sees ids already
                # persisted from a PRIOR call); add_episodes_bulk now dedupes
                # them (first wins), so the true "skipped" count must include
                # whatever it silently dropped -- reporting `len(episode_specs)`
                # here would otherwise overstate how many episodes actually
                # got stored (adversarial review, 2026-09-12: migrate_dup.py).
                skipped += len(episode_specs) - n_episodes

            n_summaries = 0
            seen_summary_ids = set(self.store.items)
            for spec in summary_specs:
                summary_id = spec.get("item_id")
                # Migration ids identify source records, including duplicate
                # lines within this batch. Handle replay here; ordinary
                # add_facts retains strict caller-supplied id collision checks.
                if summary_id in seen_summary_ids:
                    skipped += 1
                    continue
                seen_summary_ids.add(summary_id)
                result = self.add_facts(
                    [spec], project=spec.get("project", "default"), event_time=spec.get("event_time")
                )
                n_summaries += len(result["added"])

            return {"episodes": n_episodes, "summaries": n_summaries, "skipped": skipped}
