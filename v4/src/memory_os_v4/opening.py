"""4.5.0, Lot 2 (v7): the one way to stop an opening, whatever it is doing.

An opening (``MemoryV4``: the items, the receipts, the blocks, the integrity checks, the changes, the work state, the
purge registry, BM25, the entities, the facets, the chunks, the vector cache; then ``MemoryV4.load_retrieval``) runs in one
thread, inside :func:`stoppable`. From there, and only in that thread:

- every loop over something whose size is the store's goes through :func:`each` (or calls :func:`checkpoint`): the stop is
  seen at the next element, never after the whole of it, and a file is read line by line, never whole;
- every SQL statement is interrupted by SQLite itself (:func:`watched`), whatever Python does with its rows.

A stop raises :class:`~memory_os_v4.engine_errors.OpeningAborted`; the opening then ends as any failed one: connections
closed, then the lease. Outside :func:`stoppable`, :func:`each` gives its argument back: nothing is added to any other path.

What cannot be interrupted, one native call each, waited for: the parsing of ONE line, record or derived document
(``bm25.json``, ``entities.json``, ``ids.json``, ``chunk_map.json``, ``access.json``, ``meta.json``, ``embeddings.npy``, the metadata
of SQLite, a registry of purges); a sort, a copy, or a filter without any call (``SQLiteStore.load``), of the items already
in memory; NumPy stacking the vectors (Python for each: about 0.07 s for 100,000 of 384, measured on one Mac); FAISS taking
them; the encoder computing the vectors that are missing under the lease (JSONL); the end of
a SQLite connection (its last fsync, the checkpoint of its WAL). ``test_opening_450`` stops an opening at its lines, one
after the other, to prove the rest.
"""
from __future__ import annotations

import contextlib
import sqlite3
import threading
import traceback

from .engine_errors import OpeningAborted

VM_STEPS = 1000                 # between two looks at the stop inside a SQL statement
_thread = threading.local()


@contextlib.contextmanager
def stoppable(asked):
    """In this thread, while the block runs: ``asked()`` true, the opening ends at its next element. None: never."""
    before = getattr(_thread, "asked", None)
    _thread.asked = asked
    try:
        yield
    finally:
        _thread.asked = before


def stopped() -> bool:
    asked = getattr(_thread, "asked", None)
    return asked is not None and asked()


def checkpoint() -> None:
    if stopped():
        raise OpeningAborted("stopped while the store was being opened")


def each(items):
    """``items``, with a :func:`checkpoint` before each; ``items`` itself outside :func:`stoppable`."""
    return items if getattr(_thread, "asked", None) is None else _each(items)


def _each(items):
    try:
        for item in items:
            checkpoint()
            yield item
    except OpeningAborted:
        if isinstance(items, sqlite3.Cursor):
            items.close()
        raise


def forget(exc: BaseException) -> None:
    """Drop what the frames of ``exc`` (and of what it follows) still hold, before the connections are closed: a cursor kept
    by a traceback keeps the native connection open behind ``close()``, and the lease would be released before it."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        traceback.clear_frames(exc.__traceback__)
        exc = exc.__cause__ or exc.__context__


def watch(connection) -> None:
    """From now on, SQLite interrupts the statements of ``connection`` once the stop of THIS thread is asked."""
    asked = getattr(_thread, "asked", None)
    if asked is not None:
        connection.set_progress_handler(lambda: 1 if asked() else 0, VM_STEPS)


def unwatch(connection) -> None:
    connection.set_progress_handler(None, 0)


@contextlib.contextmanager
def watched(connection):
    """:func:`watch` for a block, under the lock of the engine (no other thread uses the connection meanwhile)."""
    watch(connection)
    try:
        yield
    finally:
        unwatch(connection)
