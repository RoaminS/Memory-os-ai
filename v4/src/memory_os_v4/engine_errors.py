"""4.5.0, Lot 2: the refusals of the engine (:mod:`memory_os_v4.memory`, which exports them), apart from it: the server
answers ``/health`` and refuses calls before the engine and numpy are imported (:mod:`memory_os_v4.startup`)."""
from __future__ import annotations


class RetrievalUnavailable(RuntimeError):
    code = 'retrieval_unavailable'


class RetrievalInitializing(RetrievalUnavailable):
    """4.5.0 (Lot 2): another thread is loading the encoder (``MemoryV4.load_retrieval``); nothing was done."""
    code = 'engine_initializing'


class OpeningAborted(RuntimeError):
    """4.5.0 (Lot 2): the process was asked to stop while the store was being opened; everything was closed again."""
