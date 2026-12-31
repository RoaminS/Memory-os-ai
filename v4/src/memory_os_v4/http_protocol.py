"""4.5.0, Lot 4: the HTTP/1.1 connection of the shared server: ``uvicorn``'s h11 protocol, and what a connection may cost before
the guard (``http_security.LocalHTTPGuard``) has said yes. The guard sees requests; bytes are parsed before it.

- A connection is a STRANGER until the head of its first request is whole: ``Limits.stranger_s`` to send it, then closed.
  A client of the owner sends its head at once, so it is a stranger for an instant only.
- Strangers take descriptors, and a process has few (256 by default under launchd, 1 024 under systemd: D). ``prepare``
  raises the soft limit towards the hard one, without touching any service file, and ``http_security.stranger_budget``
  gives the strangers what is left beyond a reserve for the owner's own connections. One more closes the oldest that has sent
  NOTHING (the bytes of a connection are looked at in the system, unread: accepted in a batch, a client's head may still
  be waiting there), else the oldest. Closing the newcomer instead, when it is silent, was measured worse: a client of the
  owner is often accepted before its first bytes arrive (``bench/hostile_450.py``, mute). A connection closed here frees its descriptor
  only at the next turn of the loop, and asyncio accepts as many connections in one turn as the listen backlog: the server
  listens with ``Limits.accept_batch`` (uvicorn's 2 048 let a batch of strangers exhaust 256 descriptors). While it is a stranger, a connection reads ``STRANGER_READ`` bytes at a time (Windows: the 64 KiB of asyncio's proactor transport, which has no such setting).
- The bytes are given to the parser ``SLICE`` at a time, the event loop running in between: h11 parses everything it holds
  in one go, and 256 KiB in fragments of one byte took it 0.2 s during which nobody else was served. A body announced by
  its length costs one event whatever its size: ``WIDE_SLICE``.
- Once the head of a request is parsed, nothing more is parsed until the guard has decided. A refused caller is closed with
  its body unread.
- A body in more than ``Limits.fragments`` pieces is refused (400), whoever sends it.
- Windows: a connection reset before it is accepted fails the accept (winerror 64), and asyncio's proactor loop then CLOSES
  the listening socket: the process lives on and serves nobody any more, whoever sent that reset, without any token (CPython
  3.11, ``proactor_events._start_serving``; met by the second CI trial of 4.5.0). ``KEEPING_LOOP`` accepts the next one.
- Elsewhere ``KEEPING_LOOP`` is asyncio's own loop, never uvicorn's "auto", which takes uvloop where it is installed: what is
  said above of a stranger (its reads, its bytes looked at in the system, one batch of accepts) is said of asyncio's.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import socket
import sys

import h11
from uvicorn.protocols.http.flow_control import FlowControl
from uvicorn.protocols.http.h11_impl import H11Protocol

from . import http_security

SLICE = 4096
WIDE_SLICE = 65536
STRANGER_READ = 16384
TRIED_LIMITS = (65536, 10240, 4096, 2048, 1024)


def prepare() -> int | None:
    """At the start of the HTTP server: the soft limit of descriptors raised as far as the hard one allows (the first
    accepted of the hard limit and ``TRIED_LIMITS``), and the budget of strangers set from it. Returns the soft limit,
    None where there is none to read (Windows). Never a service file: a definition changed by us would no longer be ours."""
    try:
        import resource
    except ImportError:
        http_security.BUDGET["strangers"] = http_security.stranger_budget()
        return None
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    bounded = hard != resource.RLIM_INFINITY
    for wanted in sorted({*TRIED_LIMITS, *((hard,) if bounded else ())}, reverse=True):
        if wanted <= soft:
            break
        if bounded and wanted > hard:
            continue
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
            break
        except (ValueError, OSError):
            continue
    soft = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    http_security.BUDGET["strangers"] = http_security.stranger_budget(soft_descriptors=soft)
    return soft


# What an accept says of ONE connection its peer has given up: ERROR_NETNAME_DELETED, ERROR_CONNECTION_ABORTED, WSAECONNABORTED,
# WSAECONNRESET, WSAENOTCONN. Each one consumed a connection: accepting again cannot spin without a client. Any other error is
# about the listener or the machine, and stays asyncio's.
LOST_WINERRORS = frozenset({64, 1236, 10053, 10054, 10057})


def lost(exc) -> bool:
    return isinstance(exc, OSError) and getattr(exc, "winerror", None) in LOST_WINERRORS


class Accepting(asyncio.Future):
    """The next connection of ``listener`` that is still there: ``accept(listener)``, again after each one that was lost.
    Cancelled at once with it, as the future of ``accept`` would be (the end of the server)."""

    def __init__(self, accept, listener, *, loop):
        super().__init__(loop=loop)
        self._accept, self._listener, self._pending = accept, listener, None
        self._again()

    def _again(self) -> None:
        while True:
            try:
                self._pending = self._accept(self._listener)
                break
            except OSError as exc:                      # the accept itself may say it, before anything is pending
                if not lost(exc) or self._listener.fileno() == -1:
                    raise
        self._pending.add_done_callback(self._answered)

    def _answered(self, pending) -> None:
        exc = None if pending.cancelled() else pending.exception()
        if self.done():                                 # cancelled meanwhile: a connection that came is not kept
            if not pending.cancelled() and exc is None:
                pending.result()[0].close()
        elif pending.cancelled():
            super().cancel()
        elif exc is None:
            self.set_result(pending.result())
        elif lost(exc) and self._listener.fileno() != -1:
            try:
                self._again()
            except OSError as other:
                self.set_exception(other)
        else:
            self.set_exception(exc)

    def cancel(self, msg=None) -> bool:
        if self._pending is not None:
            self._pending.cancel()
        return super().cancel(msg)


def about_a_lost_accept(context) -> bool:
    """asyncio also awaits each accept in a task of its own, that nobody reads: one traceback per lost connection."""
    coroutine = getattr(context.get("future"), "get_coro", lambda: None)()
    return lost(context.get("exception")) and getattr(coroutine, "__name__", "") == "accept_coro"


KEEPING_LOOP = "asyncio"                                # never uvloop, installed or not: its transport has no ``max_size``
if sys.platform == "win32":
    class _KeepingProactor(asyncio.IocpProactor):
        def accept(self, listener):
            return Accepting(super().accept, listener, loop=self._loop)

    class KeepingLoop(asyncio.ProactorEventLoop):
        def __init__(self) -> None:
            super().__init__(_KeepingProactor())

        def call_exception_handler(self, context) -> None:
            if not about_a_lost_accept(context):
                super().call_exception_handler(context)

    KEEPING_LOOP = f"{__name__}:KeepingLoop"


class _Flow(FlowControl):
    """``uvicorn`` resumes the reading when the application wants more: what is held here goes first."""

    def __init__(self, transport, connection):
        super().__init__(transport)
        self._connection = connection

    def resume_reading(self) -> None:
        if self.read_paused and self._connection.holds():
            self.read_paused = False
            self._connection.later()
        else:
            super().resume_reading()


class GuardedProtocol(H11Protocol):
    def __init__(self, config, server_state, app_state, _loop=None) -> None:
        super().__init__(config=config, server_state=server_state, app_state=app_state, _loop=_loop)
        self.limits = http_security.LIMITS
        self._bytes, self._deciding, self._planned = bytearray(), False, False
        self._slice, self._fragments, self._request = SLICE, 0, 0
        self._expiry, self._spoke = None, False
        # One table per server (``server_state`` is), the oldest first.
        if not hasattr(server_state, "memory_os_strangers"):
            server_state.memory_os_strangers = OrderedDict()
        self._strangers = server_state.memory_os_strangers
        served, parsed = self.app, self.conn.next_event

        async def app(scope, receive, send):
            scope[http_security.CONNECTION], mine = self, self._request
            try:
                await served(scope, receive, send)
            finally:
                if self._request == mine:       # else the next request, sent in advance, is already being decided
                    self.decided()              # whatever the guard did: a connection that is kept is read again

        def next_event():
            event = parsed()
            if isinstance(event, h11.Request):
                self.headed()
                self._deciding, self._fragments, self._request = True, 0, self._request + 1
                self._slice = SLICE if any(name == b"transfer-encoding" for name, _ in event.headers) else WIDE_SLICE
            elif isinstance(event, h11.Data):
                self._fragments += 1
                if self._fragments > self.limits.fragments and self._slice == SLICE:
                    raise h11.RemoteProtocolError("too many fragments")
            elif isinstance(event, h11.EndOfMessage):
                self._slice = SLICE             # the next head
            return event
        self.app, self.conn.next_event = app, next_event

    # -------------------------------------------------------------------------------------------- said by the guard
    def headed(self) -> None:
        """A whole head arrived: no longer a stranger, whatever the guard says of it next."""
        if self._strangers.pop(self, None) is not None:
            if self._expiry is not None:
                self._expiry.cancel()
            if "max_size" in getattr(self.transport, "__dict__", ()):       # uvloop's transport has none
                del self.transport.max_size

    def known(self) -> None:
        """The token was shown (always after ``headed``)."""
        self.headed()

    def decided(self) -> None:
        """The body is wanted, or the request is over."""
        self._deciding = False
        self.later()

    # ----------------------------------------------------------------------------------------------- asyncio.Protocol
    def connection_made(self, transport) -> None:
        super().connection_made(transport)
        self.flow = _Flow(transport, self)
        if hasattr(transport, "max_size"):                  # asyncio's selector transport: what one read may take
            transport.max_size = STRANGER_READ
        allowed = min(self.limits.strangers, http_security.BUDGET["strangers"])
        self._strangers[self] = True
        while len(self._strangers) > allowed:
            victim = next((one for one in self._strangers if not one.spoken()), None) or next(iter(self._strangers))
            del self._strangers[victim]
            victim.transport.abort()
        self._expiry = self.loop.call_later(self.limits.stranger_s, self._expired)

    def spoken(self) -> bool:
        """Its bytes have come, read or still in the system: accepted in a batch of up to 100 while the loop is busy, a
        client's head may be waiting there (looked at, never read)."""
        if not self._spoke:
            try:
                self._spoke = bool(self.transport._sock.recv(1, socket.MSG_PEEK))
            except (AttributeError, OSError, ValueError):
                pass
        return self._spoke

    def _expired(self) -> None:
        if self._strangers.pop(self, None) is not None:
            self.transport.abort()

    def connection_lost(self, exc) -> None:
        self.known()
        self._bytes.clear()
        super().connection_lost(exc)

    def data_received(self, data: bytes) -> None:
        self._spoke = True
        self._bytes += data
        self.transport.pause_reading()
        self._feed()

    # ----------------------------------------------------------------------------------------------- a slice at a time
    def holds(self) -> bool:
        return bool(self._bytes)

    def later(self) -> None:
        if not self._planned:
            self._planned = True
            self.loop.call_soon(self._feed_later)

    def _feed_later(self) -> None:
        self._planned = False
        self._feed()

    def _feed(self) -> None:
        if self.transport.is_closing():
            self._bytes.clear()
            return
        if self._deciding or self.flow.read_paused:
            return                              # ``decided``, or ``_Flow.resume_reading``, comes back here
        if self._bytes:
            data = bytes(self._bytes[:self._slice])
            del self._bytes[:self._slice]
            super().data_received(data)
        if self._bytes:
            self.later()
        elif not self._deciding and not self.flow.read_paused and not self.transport.is_closing():
            self.transport.resume_reading()
