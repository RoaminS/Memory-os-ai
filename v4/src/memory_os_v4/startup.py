"""4.5.0, Lot 2: the background start of the shared HTTP server (``--warm``): the port first, then the store, then the
model.

One thread, started once the port is bound, walks :data:`STATES`:

``starting``           the store is being opened (integrity probes, writer lease, lexical indexes);
``store_ready``        the store is open: every operation that needs no encoder is served;
``retrieval_loading``  the encoder is being loaded and the missing vectors computed, outside the engine lock;
``ready``              everything is served (at once after ``store_ready`` in the lexical profile);
``failed``             :attr:`EngineStartup.reason` says what: ``store_failed`` (the process ends with the error, as it
                       always did); the code of a :class:`~memory_os_v4.engine_errors.StoreRefused` (Lot 5: a purge forbids
                       this store: the process stays up and every operation is refused with that code, instead of a
                       service manager restarting it for ever); or ``retrieval_unavailable`` (the process stays up, tasks and other model-free
                       operations are served; a call that needs the model starts another load, at most one every
                       :data:`RETRY_S`).

While a state refuses an operation, the server answers at once (:func:`refusal`), before any receipt or transaction:
``outcome: not_started`` is exact. A mutation with a ``request_id`` first has its receipt looked for (``server``), and
while the store is not open the answer is ``outcome: unknown``. The JSONL store loads its encoder inside its constructor (its vectors are files): it
goes from ``starting`` to ``ready``, and a model it cannot load is a start that fails, as before.

Stop: :meth:`EngineStartup.stop` never waits for the encoder (a native load cannot be interrupted, it holds neither the
engine lock nor a file of the store: v5, the encoder of a JSONL store too, loaded before its lease,
:meth:`EngineStartup.abandonable`); it waits, :data:`STOP_WAIT_S` in all however often it is called, for the store
being opened (v7: whatever the opening is doing, on both backends, it gives up at its next element or within its SQL
statement: ``opening``, which names the few native calls that are waited for) or the model being copied (which gives up at
its next block, its partial files removed: ``ops.provision``), so that the lease is released and no WAL file is left
behind. The same holds for the indexes that the loaded encoder installs under the engine lock, which the close of the
engine waits for. A copy that does not give up in time is abandoned with the process; the next start removes what it left.
"""
from __future__ import annotations

import contextlib
import logging
import threading
from time import monotonic
from typing import Callable

from .engine_errors import OpeningAborted, StoreRefused, store_remedy
from .opening import stoppable

logger = logging.getLogger("memory_os_v4.server")

STATES = ("starting", "store_ready", "retrieval_loading", "ready", "failed")
RETRY_S = 30.0
STOP_WAIT_S = 8.0
INITIALIZING = "engine_initializing"


class StoreFailed(StoreRefused):
    """The store could not be opened: what the calls are told until the process has ended."""
    code = "store_failed"

    def __init__(self) -> None:
        super().__init__(store_remedy(self.code))


def store_refusal(refused: StoreRefused, *, unread_receipt: bool = False) -> dict:
    """The answer to any operation while the store is refused. As for a starting server, ``unread_receipt`` (a mutation
    with a ``request_id``) makes the outcome ``unknown``: this attempt did nothing, an earlier one cannot be read."""
    return {"ok": False, "code": refused.code, "retryable": False, "error": str(refused),
            "outcome": "unknown" if unread_receipt else "not_started",
            **({"same_request_id": True} if unread_receipt else {})}


def refusal(code: str, *, unread_receipt: bool = False) -> dict:
    """The answer to an operation that the current state cannot serve: nothing was executed, nothing was recorded.

    ``unread_receipt``: a mutation with a ``request_id`` while the store is not open: THIS attempt is refused, but an
    earlier one may have been executed (its answer lost, for instance by this very restart), and its receipt cannot be
    read yet. ``outcome: unknown``: the caller must ask again with the same ``request_id``, never with a new one."""
    if unread_receipt:
        return {"ok": False, "code": INITIALIZING, "outcome": "unknown", "retryable": True, "same_request_id": True,
                "error": "The memory engine is starting: whether this request_id was already executed is not known yet. "
                         "Try again in a few seconds with the SAME request_id."}
    if code == INITIALIZING:
        return {"ok": False, "code": code, "outcome": "not_started", "retryable": True,
                "error": "The memory engine is starting; nothing was executed. Try again in a few seconds."}
    return {"ok": False, "code": code, "outcome": "not_started",
            "error": "Retrieval encoder unavailable; tasks remain usable."}


class EngineStartup:
    """``open_engine(stopped)`` opens and publishes the engine (``stopped()`` true: give up); ``prepare_model()`` runs
    before the model is loaded, or before the engine is opened when ``model_first``; ``on_fatal()`` asks the transport
    to end once the store could not be opened (:attr:`error`: the exception to end with)."""

    def __init__(self, open_engine: Callable, *, prepare_model: Callable = lambda: None, model_first: bool = False,
                 on_fatal: Callable = lambda: None, clock: Callable[[], float] = monotonic) -> None:
        self._open, self._prepare, self._model_first = open_engine, prepare_model, model_first
        self._on_fatal, self._clock = on_fatal, clock
        self._stopped = threading.Event()
        self._guard = threading.Lock()
        self._thread: threading.Thread | None = None
        self._encoding = False          # in native code that holds nothing of the store: never waited for
        self._failed_at = 0.0
        self._stop_by: float | None = None
        self._engine = None
        self._state, self.reason = "starting", None
        self.error: BaseException | None = None
        self.refused: StoreRefused | None = None        # the store is not served: what every call is told

    @property
    def state(self) -> str:
        """One of :data:`STATES`. A thread that died without a word (a native library may end it, or raise what no
        handler names) never leaves a state that promises progress for ever."""
        with self._guard:
            thread, state = self._thread, self._state
            if (state in ("starting", "store_ready", "retrieval_loading") and thread is not None
                    and not thread.is_alive() and not self._stopped.is_set() and self._state == state):
                logger.error("the start-up thread ended without a result while %s", state)
                if state == "starting":
                    self.error = self.error or RuntimeError("the start-up thread ended while the store was being opened")
                    self.refused = StoreFailed()
                self._fail("store_failed" if state == "starting" else "retrieval_unavailable")
                if state == "starting":
                    self._on_fatal()
            return self._state

    @state.setter
    def state(self, value: str) -> None:
        self._state = value

    def stopped(self) -> bool:
        return self._stopped.is_set()

    @contextlib.contextmanager
    def abandonable(self):
        """4.5.0 (v5): a step of the thread in native code that holds nothing of the store (the encoder of a JSONL
        store, loaded before its lease): :meth:`stop` does not wait for it, and the process may end under it."""
        self._encoding = True
        try:
            yield
        finally:
            self._encoding = False

    # ------------------------------------------------------------------------------------------------ the thread
    def start(self) -> None:
        self._spawn(self._run)

    def _spawn(self, target) -> None:
        # Daemon: a load that cannot be interrupted never holds the end of the process (see ``stop`` and ``busy``).
        thread = threading.Thread(target=target, name="memory-os-startup", daemon=True)
        thread.start()
        self._thread = thread                           # once alive: ``state`` takes a dead thread for a failure

    def _run(self) -> None:
        try:
            if self._model_first:
                self._prepare()
            engine = self._engine = self._open(self._stopped.is_set)
        except OpeningAborted:
            return                                      # stopped: the store is closed again, the lease released
        except StoreRefused as exc:
            logger.error("the store was not opened: %s (docs/OPERATIONS.md, Physical purge)", exc.code)
            self.refused = exc
            self._fail(exc.code)
            return
        except BaseException as exc:  # noqa: BLE001 - the main thread ends the process with it
            self.error, self.refused = exc, StoreFailed()
            self._fail("store_failed")
            self._on_fatal()
            return
        if self._stopped.is_set():
            return
        self.state = "store_ready"
        if engine._retrieval_ready:
            self.state = "ready"
            return
        self._load()

    def _load(self) -> None:
        self.state = "retrieval_loading"
        try:
            if not self._model_first:
                self._prepare()
            if self._stopped.is_set():
                return
            self._encoding = True
            with stoppable(self._stopped.is_set):       # v7: what it does under the engine lock ends at a stop
                self._engine.load_retrieval()
        except BaseException as exc:  # noqa: BLE001 - whatever the model raised, the panic of a native library (not an
            # ``Exception``) and the SystemExit of an interrupted copy included: the store stays served
            if self._stopped.is_set():
                return
            from .logsafe import exception_summary
            logger.error("the retrieval model could not be loaded; tasks remain usable: %s", exception_summary(exc))
            self._fail("retrieval_unavailable")
        else:
            self.state, self.reason = "ready", None
        finally:
            self._encoding = False

    def _fail(self, reason: str) -> None:
        self._failed_at = self._clock()
        self.reason = reason
        self.state = "failed"

    # ------------------------------------------------------------------------------------------------- the calls
    def refuses(self, needs_model: bool) -> str | None:
        """The refusal code of an operation in the current state, or None when it can be served."""
        state = self.state
        if state == "ready":
            return None
        if self.refused is not None:
            return self.refused.code
        if state == "starting":
            return INITIALIZING
        if not needs_model:
            return None
        if state != "failed":
            return INITIALIZING
        self._retry()
        return "retrieval_unavailable"

    def _retry(self) -> None:
        with self._guard:
            if (self._state == "failed" and not self._stopped.is_set()
                    and self._clock() - self._failed_at >= RETRY_S):
                self._state = "retrieval_loading"
                self._spawn(self._load)

    def store_open(self) -> bool:
        return self.state != "starting" and self.refused is None

    def not_ready(self) -> str | None:
        """The ``reason`` of ``/ready``: None once ready, else the failure or the state."""
        state = self.state
        return None if state == "ready" else self.reason or state

    # -------------------------------------------------------------------------------------------------- the stop
    def stop(self, timeout: float = STOP_WAIT_S) -> None:
        """No further step; then wait for the thread, unless the encoder is being loaded."""
        self._stopped.set()
        if self._stop_by is None:
            self._stop_by = monotonic() + timeout
        while self.busy() and not self._encoding and monotonic() < self._stop_by:
            self._thread.join(0.05)

    def busy(self) -> bool:
        """The thread is still running (in native code after :meth:`stop`): an ordinary interpreter exit would tear
        the modules down under it."""
        return self._thread is not None and self._thread.is_alive()
