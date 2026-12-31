"""4.5.0, Lot 0: an event loop whose clock is VIRTUAL, for the tests of a duration that involve no other process, thread nor
socket (a helper, not a test module).

``loop.time()`` (the clock of every anyio deadline: ``fail_after``, ``move_on_after``, ``sleep``, a cancel scope) advances only
when nothing is ready to run, and then jumps straight to the next timer. The work itself takes no time, whatever the machine does:
a bound of the product is measured EXACTLY (too short and too long both fail), and costs no real second. When nothing is ready
and no timer is left, nothing can ever happen any more: the run fails at once instead of hanging.

Limit: an event that comes from a thread, a child process or a socket is not waited for (the clock would jump over it): such a
test keeps the real clock.

A call that BLOCKS the loop takes no virtual time, yet no deadline of anyio can fire while it lasts. Two guards, both checked at
the end of ``run`` (the run fails, even when the code under test swallows what it raised, and whatever it returned):

* ``time.sleep`` is refused during ``run``;
* any other blocking call (``Event.wait``, a synchronous read or write of a disk or a socket, ``subprocess.run``, a long
  computation, a ``sleep`` bound before the run by ``from time import sleep``...) is caught by the REAL clock, read on its own
  (``time.perf_counter`` as it was when this module was imported, so that a test that replaces it changes nothing): one turn of
  the loop (the work between two waits, the start and the end of the run included) may last ``STALL_S`` real seconds at most, and
  the whole run ``REAL_S``. On the virtual clock the work of a turn takes milliseconds (the longest run of the suite: 0.58 s
  in all, measured in cold processes): both limits leave a loaded machine a wide margin.

NOT seen, declared: a blocking call shorter than ``STALL_S`` whose sum stays below ``REAL_S`` (a bound of the product shorter than
that needs a test on the real clock), and a call that never returns (no deadline can cut it: the run hangs, as it did on the
real clock).
"""
import asyncio
import selectors
import time

import anyio

STALL_S = 2.0       # real seconds one turn of the loop may last (the margin of the former tests on the real clock: 2 s)
REAL_S = 5.0        # real seconds a whole run may last (the longest run of the suite: 0.58 s; 20 s in v4)
_REAL = time.perf_counter


class _Selector:
    def __init__(self) -> None:
        self._real, self.now = selectors.DefaultSelector(), 1000.0
        self.turn, self.longest = _REAL(), 0.0      # the real start of the current turn, the longest turn so far

    def stalled(self) -> float:
        """The real seconds of the longest turn, the current one included."""
        self.longest = max(self.longest, _REAL() - self.turn)
        return self.longest

    def __getattr__(self, name):
        return getattr(self._real, name)

    def select(self, timeout=None):
        self.stalled()
        try:
            return self._select(timeout)
        finally:
            self.turn = _REAL()

    def _select(self, timeout):
        events = self._real.select(0)
        if events or (timeout is not None and timeout <= 0):
            return events
        # ``anyio.sleep_forever`` is a timer at infinity, which asyncio cuts into waits of 24 h (``MAXIMUM_SELECT_TIMEOUT``).
        if timeout is None or timeout >= 24 * 3600:
            raise RuntimeError("virtual clock: nothing is ready and no timer is left, the scenario waits for ever")
        self.now += timeout
        return []


class VirtualLoop(asyncio.SelectorEventLoop):
    def __init__(self) -> None:
        self._virtual = _Selector()
        super().__init__(self._virtual)

    def time(self) -> float:
        return self._virtual.now


class VirtualClock:
    """``run(function, *args)``: ``anyio.run`` on a fresh :class:`VirtualLoop`; ``elapsed``: the virtual seconds the last run
    took, its end included, also when it raised; ``real``: its real seconds. ``stall_s``, ``real_s``: the limits of the real
    clock (a test of the guard itself lowers them)."""

    def __init__(self, stall_s: float = STALL_S, real_s: float = REAL_S) -> None:
        self.elapsed = self.real = None
        self.stall_s, self.real_s = stall_s, real_s

    def run(self, function, *args):
        loops, blocked, sleep = [], [], time.sleep

        def factory():
            loops.append(VirtualLoop())
            return loops[-1]

        def refused(seconds):
            blocked.append(seconds)
            raise AssertionError(f"virtual clock: time.sleep({seconds}) blocks the event loop, no deadline can fire")
        time.sleep, started = refused, _REAL()
        try:
            return anyio.run(function, *args, backend_options={"loop_factory": factory})
        finally:
            time.sleep = sleep
            self.real = _REAL() - started
            self.elapsed = loops[-1].time() - 1000.0 if loops else None
            if blocked:
                refused(blocked[0])
            stalled = max((loop._virtual.stalled() for loop in loops), default=0.0)
            if stalled > self.stall_s or self.real > self.real_s:
                raise AssertionError(f"virtual clock: a call blocked the event loop for {stalled:.2f} real seconds in one turn "
                                     f"(limit {self.stall_s} s), {self.real:.2f} in all (limit {self.real_s} s): no deadline "
                                     "can fire while it lasts")
