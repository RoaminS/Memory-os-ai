"""4.5.0, Lot 2: the refusals of the engine (:mod:`memory_os_v4.memory`, which exports them), apart from it: the server
answers ``/health`` and refuses calls before the engine and numpy are imported (:mod:`memory_os_v4.startup`)."""
from __future__ import annotations


class RetrievalUnavailable(RuntimeError):
    code = 'retrieval_unavailable'


class RetrievalInitializing(RetrievalUnavailable):
    """4.5.0 (Lot 2): another thread is loading the encoder (``MemoryV4.load_retrieval``); nothing was done."""
    code = 'engine_initializing'


class StoreRefused(ValueError):
    """4.5.0 (Lot 5): the store is intact and must not be opened: serving it would give back what a purge erased. Not a
    crash: the process stays up and says why (``startup``), since a restart would only be refused again. ``code`` is one of
    :data:`STORE_REFUSALS`; the message holds no path, no caller data and no stored value."""
    code = "store_refused"


# Every ``code`` of ``purge_registry.PurgeRegistryError``: what ``/ready`` and the tools say, and what the relay takes for
# "this server has not opened its store", never for another store.
STORE_REFUSALS = frozenset({
    "purge_registry_not_applied", "purge_registry_altered", "purge_registry_missing",
    "purge_registry_busy", "purge_registry_full", "purge_registry_unsynced", "purge_registry_shared",
    "purge_registry_conflict"})


# Every reason for which a store is NOT served until an operator acts (``failed``, as opposed to starting): asking again
# changes nothing. The relay stays up, says the cause and the remedy, and goes on as soon as the server is sound.
STORE_FAILURES = STORE_REFUSALS | {"store_failed"}


def store_remedy(code: str) -> str:
    """One line for the person in front of a client: the cause, then what to do. Fixed text, from the code alone."""
    if code == "purge_registry_not_applied":
        return ("the memory server refuses its store: a purge decided for it is not finished (purge_registry_not_applied). "
                "The operator has to finish the purge (memory-os-admin purge --resume: a preview that says what it would "
                "erase), then restart the memory service")
    if code in STORE_REFUSALS:
        return (f"the memory server refuses its store: the record of its purges is missing or cannot be trusted ({code}). "
                "The operator has to put the purge registry back, then restart the memory service")
    return (f"the memory server could not open its store ({code}). The operator has to read the server log, repair the "
            "cause, then restart the memory service")


class OpeningAborted(RuntimeError):
    """4.5.0 (Lot 2): the process was asked to stop while the store was being opened; everything was closed again."""
