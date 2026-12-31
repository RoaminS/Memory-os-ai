"""Fail-closed security for the local HTTP transport (stdio is unchanged).

4.5.0 (Lot 2), the header ``Memory-OS-Expected-Store`` (optional, on any request): the store the client has verified,
as the lowercase SHA-256 of its ``store_instance_id`` (UTF-8). Checked after the authentication and BEFORE the request
reaches MCP: a malformed or repeated header is refused (400), another store than the one served is refused (412), nothing
executed in both cases. While the store is not open yet, nothing can be compared here: the tool call is then refused by
the start itself or compared by ``server._dispatch`` on the engine that executes it (``store_mismatch``). Absent: no
check, as before. The server says that it enforces the header with a header of its own on every authenticated
answer, ``Memory-OS-Expected-Store-Contract: sha256-v1`` (the body of ``memory_request_status`` is a closed contract,
``l3-v2``, and does not change). A server older than 4.5.0 ignores the one and never sends the other: a client may claim
the guarantee only after having read it.

4.5.0 (Lot 4), the bounds of the guard (:class:`Limits`). They protect the server from an agent in a loop, a body of any size
and a process without the token; they are far above what several clients of one person do (``bench/load_450.py``):

- rate and concurrency of the authenticated requests. A request beyond them WAITS for its turn, first come first served, at
  most ``wait_s`` for each of the two; a connection has one request in flight, so every connection has the same share of
  what is left, and one that insists passes nobody. A connection alone is also held to ``connection_per_s``: below the
  whole budget, so that a client in a loop slows itself down before it meets the others. Past the wait: 429
  ``rate_limited`` with ``Retry-After``, itself answered after ``wait_s``, so that asking again at once earns nothing.
  ``/health`` and ``/ready`` are never limited; the standing ``GET /mcp`` streams are counted apart;
- the body: at most ``body_bytes``, 413 ``payload_too_large``. A declared ``Content-Length`` is refused before any byte is
  read; whatever was declared, the bytes RECEIVED are counted. Whole within ``body_timeout_s``, or 408; all the bodies
  together at most ``bodies_bytes`` (429), each given back when its request ends, however it ends (the body read only to
  be thrown away before a 429 included). A compressed body is refused (415): nothing here would expand it;
- without the token: 401 (400, 403, 421) at the pace of ``strangers_per_s``, then each one after a wait, never a 429: a
  client with an old token is told so. A client that HAS the token never waits for these. ``http_protocol`` bounds the rest
  (how many such connections, for how long, and what their bytes cost);
- headers that contradict each other (repeated ``Content-Length`` or ``Transfer-Encoding``, both, a length that is none): 400.

Refusals of an unknown caller and 408 CLOSE the connection, the body unread; a 413 only when the length is far beyond (a
client still sending would lose the answer). Each refusal is decided before MCP: nothing
was executed (``outcome: not_started``), and the relay of 4.5.0 says so for 413 and 429 (``ops.relay.REFUSED_STATUS``). Every
answer carries ``Cache-Control: no-store`` and ``nosniff``.

What a process that HAS the token can still do, measured (``bench/hostile_450.py``): about 200 connections that ask again at
once leave the others nothing (0 calls of 30 served); 100 are still shared. It can also hold the places with bodies that do
not end, or simply erase the memory. Every client shows the same token from the same address: nothing tells them apart,
and the token is the whole trust of a local installation. A token per client (5.0.0) will.
"""
from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass
import hashlib
import hmac
import logging
import math
import os
from pathlib import Path
import re
import stat
from time import monotonic

import anyio
from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Match

from . import _winfs, authorization, telemetry

logger = logging.getLogger("memory_os_v4.http_security")


def load_http_token(path: str | Path | None) -> bytes:
    """Read an owner-only, regular token file without following a symlink.

    Tokens are URL-safe ASCII, 43-256 characters (secrets.token_urlsafe(32)
    generates the recommended 256-bit token). Never include credentials in errors.
    """
    if not path:
        raise ValueError("HTTP requires MEMORY_V4_TOKEN_FILE (owner-only mode 0600)")
    fd = None
    try:
        fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or not _winfs.is_private(info, mode=0o600, fd=fd)
                or info.st_nlink != 1):
            raise ValueError("HTTP token file must be regular, owned by this user, and mode 0600")
        with os.fdopen(fd, "rb") as fh:
            fd = None
            token = fh.read(258)
        if token.endswith(b"\n"):
            token = token[:-1]
        if re.fullmatch(rb"[A-Za-z0-9_-]{43,256}", token) is None:
            raise ValueError("HTTP token must be 43-256 URL-safe ASCII characters")
        return token
    except OSError:
        raise ValueError("HTTP token file cannot be read safely") from None
    finally:
        if fd is not None:
            os.close(fd)


CONTAINER_LISTEN_ENV = "MEMORY_V4_CONTAINER_LISTEN_ALL"
CONTAINER_MARKERS = ("/.dockerenv", "/run/.containerenv")


def in_container(exists=None) -> bool:
    """A Docker (``/.dockerenv``) or Podman (``/run/.containerenv``) container."""
    exists = os.path.exists if exists is None else exists
    return any(exists(marker) for marker in CONTAINER_MARKERS)


def container_listen_allowed(environ=None, exists=None) -> bool:
    """4.1.3 (D8): ``0.0.0.0`` only INSIDE a container, behind the explicit opt-in that ``memory-os-admin serve
    --container-listen-all`` sets; never by default, and the loopback rule is unchanged outside a container."""
    environ = os.environ if environ is None else environ
    return environ.get(CONTAINER_LISTEN_ENV) == "1" and in_container(exists)


def local_security_settings(host: str, port: int, *, environ=None, exists=None) -> TransportSecuritySettings:
    loopback = host in {"127.0.0.1", "localhost", "::1"}
    container_wildcard = host == "0.0.0.0" and container_listen_allowed(environ, exists)  # noqa: S104 - compared, not bound; container opt-in only
    if not (loopback or container_wildcard) or not 1 <= port <= 65535:
        raise ValueError("HTTP ALPHA is restricted to loopback and a valid TCP port (0.0.0.0 only inside a container "
                         "with the explicit opt-in)")
    # Host/Origin protection is unchanged, including for 0.0.0.0 in a container: only loopback authorities of THIS
    # port are accepted, so the host must publish it as 127.0.0.1:<same port>.
    authorities = [f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                     allowed_hosts=authorities,
                                     allowed_origins=[f"http://{value}" for value in authorities])


EXPECTED_STORE_HEADER = "Memory-OS-Expected-Store"
EXPECTED_STORE_CONTRACT_HEADER = "Memory-OS-Expected-Store-Contract"
EXPECTED_STORE_CONTRACT = "sha256-v1"
STORE_MISMATCH = "store_mismatch"


def store_digest(store_instance_id: str) -> str:
    """The value of the header for a ``store_instance_id``, whatever its characters."""
    return hashlib.sha256(store_instance_id.encode("utf-8")).hexdigest()


def same_store(expected: str, engine) -> bool:
    identity = engine.store.meta.get("store_instance_id")
    return isinstance(identity, str) and hmac.compare_digest(store_digest(identity), expected)


@dataclass(frozen=True)
class Limits:
    """The bounds of :class:`LocalHTTPGuard` and of ``http_protocol``, constants of the product (calibration:
    ``v4/docs/OPERATIONS.md``, "Limits of the HTTP server")."""
    body_bytes: int = 8 * 1024 * 1024
    bodies_bytes: int = 128 * 1024 * 1024       # of all the requests being served
    body_timeout_s: float = 120.0
    rate_per_s: float = 200.0
    burst: int = 1000
    connection_per_s: float = 100.0
    connection_burst: int = 200
    wait_s: float = 1.0
    waiting: int = 256                          # for a place; and, apart, for their 429
    in_flight: int = 64
    streams: int = 128
    strangers_per_s: float = 20.0               # answers to callers without the token
    strangers_burst: int = 50
    strangers: int = 1024                       # at most, connections still without their head (http_protocol)
    stranger_s: float = 5.0                     # to send a whole head
    stranger_share: int = 4                     # strangers get at most this fraction of the descriptors: 1/4
    accept_batch: int = 64                      # the listen backlog, which is also what asyncio accepts in one go
    fragments: int = 16384                      # pieces of one body (http_protocol)


LIMITS = Limits()


def stranger_budget(limits: Limits = None, soft_descriptors: int | None = None) -> int:
    """How many connections may be strangers at once, and how many of their refusals may wait before being sent: a quarter
    of the descriptors of the process each (the rest: the places, streams, relays, store and logs), at least 8, at most
    ``limits.strangers``. ``soft_descriptors`` None: the limit is unknown (Windows), ``limits.strangers``."""
    limits = LIMITS if limits is None else limits
    if soft_descriptors is None:
        return limits.strangers
    return max(8, min(limits.strangers, soft_descriptors // limits.stranger_share))


BUDGET = {"strangers": LIMITS.strangers}        # set by ``http_protocol.prepare`` when the server starts
UNLIMITED_PATHS = frozenset({"/health", "/ready"})
NOTICE_EVERY_S = 60.0
DRAINED_BYTES = 1024 * 1024         # a body up to this is read, and thrown away, before a 429: the client reads its answer
CONNECTIONS_KEPT = 1024             # connections whose own pace is remembered
CONNECTION = "memory_os.connection"     # in the ASGI scope: the ``http_protocol`` connection, absent elsewhere (tests)
CLOSE = "memory_os.close"               # in the ASGI scope: the answer closes the connection


class _Pace:
    """``rate`` per second after a reserve of ``burst``. Used by the event loop only."""

    def __init__(self, rate: float, burst: int, clock):
        self._rate, self._burst, self._clock = rate, burst, clock
        self._left, self._at = float(burst), clock()

    def due(self) -> float:
        """The seconds until a request that asks now would be served, after all those that already wait."""
        now = self._clock()
        self._left, self._at = min(self._burst, self._left + max(0.0, now - self._at) * self._rate), now
        return 0.0 if self._left >= 1 else (1 - self._left) / self._rate

    def reserve(self, longest: float) -> float | None:
        """:meth:`due`, the turn being taken; None, and nothing taken, when it is later than ``longest``."""
        wait = self.due()
        if wait > longest:
            return None
        self._left -= 1
        return wait


class _BodyRefused(BaseException):
    """Raised through the application by ``receive`` while the body arrives, and caught by the guard alone: not an
    ``Exception``, so that no middleware of the application answers (or logs) it as a failure of its own."""

    def __init__(self, status: int, error: str):
        super().__init__(error)
        self.status, self.error = status, error


def _state(route) -> dict:
    """What a route is made of: its attributes, themselves, and the content of those that can change in place."""
    return {name: (value, frozenset(value) if isinstance(value, set) else dict(value) if isinstance(value, dict) else None)
            for name, value in vars(route).items()}


class RouteClasses:
    """4.5.0 (Lot 4, Codex r2): the routes that the server registers itself, each with its class, attached to the OBJECT: a
    route added beside them, on a classified path or not, before or after, has none. ``register(route)`` returns the route;
    it refuses one without a class and a second one on the same path, when the application is built."""

    def __init__(self):
        self._known: list = []          # a route is not hashable, and equals another one of the same path and endpoint

    def register(self, route):
        path = getattr(route, "path", None)
        needed = authorization.route_class(path, getattr(route, "methods", None))
        if needed is None or any(one.path == path for one, _, _ in self._known):
            raise ValueError(f"The route {path!r} has no access class of its own")
        self._known.append((route, _state(route), needed))
        return route

    def of(self, route) -> str | None:
        """The class of this very route; None when it was not registered, when it is no longer what was registered (its
        endpoint, its application, its methods, its path) or when it carries routes of its own, which nobody classified."""
        for one, state, needed in self._known:
            if one is route:
                now = _state(route)
                same = now.keys() == state.keys() and all(now[name][0] is state[name][0] and now[name][1] == state[name][1]
                                                          for name in state)
                nested = any(hasattr(getattr(route, name, None), "routes") for name in ("app", "_base_app"))
                return needed if same and not nested else None
        return None


class ClassifiedRoutes:
    """4.5.0 (Lot 4): the HTTP routes pass the authorization seam, as a middleware of the application (inside the guard:
    the token was verified and the caller named). The route a request would reach is found as the router finds it (the first
    that takes the path and the method, else the first that takes the path); it is served only when it is one of ``classes``
    and ``authorization.route_refusal`` allows it: a route without a class is refused (404 ``route_unclassified``, never
    run), a caller without the class of the route too (403). A path that reaches no route goes on to the router (its 404, or
    its redirect), nothing served: a router given another default answer is refused as well."""

    def __init__(self, app, classes: RouteClasses):
        self.app, self.classes = app, classes

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            router = scope["app"].router
            found = [(one.matches(scope)[0], one) for one in router.routes]
            route = next((one for wanted in (Match.FULL, Match.PARTIAL) for match, one in found if match is wanted), None)
            refused = None
            if route is not None or router.default != router.not_found:
                refused = authorization.route_refusal(self.classes.of(route))
            if refused is not None:
                status = 404 if refused["code"] == "route_unclassified" else 403
                await JSONResponse({"error": refused["code"], "outcome": "not_started"},
                                   status_code=status)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _contradictory(headers) -> bool:
    """RFC 9112, 6.3: two framings of one body, or a length that is not one."""
    lengths = [value for key, value in headers if key.lower() == b"content-length"]
    codings = [value for key, value in headers if key.lower() == b"transfer-encoding"]
    return (len(lengths) + len(codings) > 1 or any(re.fullmatch(rb"[0-9]{1,18}", value) is None for value in lengths)
            or any(value.strip().lower() != b"chunked" for value in codings))


class LocalHTTPGuard:
    """Protect all HTTP routes, including /health, before MCP/engine dispatch."""

    def __init__(self, app, *, settings: TransportSecuritySettings, token: bytes, engine=lambda: None,
                 limits: Limits | None = None, metrics=None, clock=monotonic, sleep=anyio.sleep):
        self.app = app
        self._engine = engine       # () -> the engine once its store is open, else None
        self.security = TransportSecurityMiddleware(settings)
        self._token = token
        self.limits = limits = LIMITS if limits is None else limits
        self._clock, self._sleep, self._metrics = clock, sleep, metrics
        self._rate = _Pace(limits.rate_per_s, limits.burst, clock)
        self._strangers = _Pace(limits.strangers_per_s, limits.strangers_burst, clock)
        self._own: OrderedDict = OrderedDict()      # the pace of each connection, the latest used last
        self._serving = {"call": 0, "stream": 0}
        self._line: deque = deque()                 # the requests that wait for a place
        self._held = 0                              # the 429 that wait to be sent
        self._slowed = 0                            # the refusals of strangers that wait to be sent
        self._bodies = 0                            # bytes
        self._refusals, self._noticed = 0, -math.inf
        if metrics is not None:
            metrics.in_flight = lambda: dict(self._serving)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        telemetry.new_request()
        send = self._private(scope, send)
        request = Request(scope)
        headers = scope.get("headers", [])
        refusal = None
        if any(sum(key.lower() == name for key, _ in headers) > 1
               for name in (b"host", b"origin", b"authorization")):
            refusal = JSONResponse({"error": "Ambiguous security headers"}, status_code=400)
        elif _contradictory(headers):
            self._count("contradictory_headers")
            refusal = JSONResponse({"error": "Contradictory body headers"}, status_code=400)
        if refusal is None:
            refusal = await self.security.validate_request(request, is_post=request.method == "POST")
        if refusal is None:
            scheme, separator, value = request.headers.get("authorization", "").partition(" ")
            if (not separator or scheme.lower() != "bearer"
                    or not hmac.compare_digest(value.encode("utf-8"), self._token)):
                refusal = JSONResponse({"error": "Unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        if refusal is not None:
            wait = self._strangers.reserve(self.limits.wait_s)
            if wait != 0.0 and self._slowed < min(BUDGET["strangers"], self.limits.strangers):
                self._count("unknown_caller_slowed")
                self._slowed += 1               # each one keeps its descriptor while it waits
                try:
                    await self._sleep(self.limits.wait_s if wait is None else wait)
                finally:
                    self._slowed -= 1
            scope[CLOSE] = True
            await refusal(scope, receive, send)
            return
        connection = scope.get(CONNECTION)
        if connection is not None:
            connection.known()
        owner = authorization.principal.set(authorization.LOCAL_OWNER)      # the holder of the token, said here
        try:
            await self._known_caller(scope, request, headers, receive, send)
        finally:
            authorization.principal.reset(owner)

    async def _known_caller(self, scope, request, headers, receive, send):
        answer = send

        async def send(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", ()), (
                    EXPECTED_STORE_CONTRACT_HEADER.lower().encode("ascii"), EXPECTED_STORE_CONTRACT.encode("ascii"))]}
            await answer(message)
        declared = request.headers.get("content-length")
        declared = None if declared is None else int(declared)
        if declared is not None and declared > self.limits.body_bytes:
            # Answered at once; the rest of a body that a mistake explains is thrown away by uvicorn as it comes, so that
            # the client, which is still sending, reads this answer (a relay then knows that nothing was executed).
            scope[CLOSE] = declared > 8 * self.limits.body_bytes
            await self._refused(413, "payload_too_large")(scope, receive, send)
            return
        if request.headers.get("content-encoding", "identity").strip().lower() != "identity":
            scope[CLOSE] = True
            await self._refused(415, "content_encoding_refused")(scope, receive, send)
            return
        kind = None
        if scope["path"] not in UNLIMITED_PATHS:
            kind = "stream" if request.method == "GET" and scope["path"].startswith("/mcp") else "call"
            reason = await self._admit(kind, scope.get("client"))
            if reason is not None:
                await self._too_many(reason, scope, receive, send, declared)
                return
        box = [0]
        started = False

        async def sending(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)
        try:
            expected = [value for key, value in headers if key.lower() == EXPECTED_STORE_HEADER.lower().encode("ascii")]
            if expected:
                if len(expected) > 1 or re.fullmatch(rb"[0-9a-f]{64}", expected[0]) is None:
                    await JSONResponse({"error": "Invalid Memory-OS-Expected-Store header"},
                                       status_code=400)(scope, receive, send)
                    return
                engine = self._engine()
                if engine is not None and not same_store(expected[0].decode("ascii"), engine):
                    await JSONResponse({"error": STORE_MISMATCH, "outcome": "not_started"},
                                       status_code=412)(scope, receive, send)
                    return
            self._body_wanted(scope)
            await self.app(scope, self._counted(receive, declared, box), sending)
        except _BodyRefused as refused:
            if not started:
                scope[CLOSE] = True
                await self._refused(refused.status, refused.error)(scope, receive, send)
        finally:
            self._bodies -= box[0]
            if kind is not None:
                self._leave(kind)

    # ------------------------------------------------------------------------------------------ turns and places
    async def _admit(self, kind: str, client) -> str | None:
        """None once the request has its turn and its place (``_leave`` gives it back); else why it has none."""
        limits = self.limits
        own = self._own.pop(client, None) or _Pace(limits.connection_per_s, limits.connection_burst, self._clock)
        self._own[client] = own
        if len(self._own) > CONNECTIONS_KEPT:
            self._own.popitem(last=False)
        alone = own.reserve(limits.wait_s)
        shared = None if alone is None else self._rate.reserve(limits.wait_s)
        if shared is None:
            return "rate"
        if max(alone, shared):
            await self._sleep(max(alone, shared))
        if kind == "stream":
            if self._serving[kind] >= limits.streams:
                return "concurrency"
            self._serving[kind] += 1
            return None
        if self._serving[kind] < limits.in_flight:
            self._serving[kind] += 1
            return None
        if len(self._line) >= limits.waiting:
            return "concurrency"
        turn = anyio.Event()
        self._line.append(turn)
        try:
            with anyio.move_on_after(limits.wait_s):
                await turn.wait()
        except BaseException:
            if turn.is_set():           # handed over by ``_leave`` just before the interruption: given back, never kept
                self._leave(kind)
            raise
        finally:
            if not turn.is_set():
                self._line.remove(turn)
        return None if turn.is_set() else "concurrency"

    def _leave(self, kind: str) -> None:
        if kind == "call" and self._line:
            self._line.popleft().set()              # the place goes to the first that waits, never through zero
        else:
            self._serving[kind] -= 1

    async def _too_many(self, reason: str, scope, receive, send, declared: int | None) -> None:
        """429, after a wait: the next attempt of a client that ignores it costs that client a second."""
        self._count(reason)
        wait = max(1, math.ceil(self._rate.due()))
        chunked = any(key.lower() == b"transfer-encoding" for key, _ in scope["headers"])
        if chunked or declared is not None and declared > DRAINED_BYTES:
            scope[CLOSE] = True
        elif declared:
            self._body_wanted(scope)
            box = [0]
            try:
                read, more = self._counted(receive, declared, box), True
                while more:
                    more = (await read()).get("more_body", False)
            except _BodyRefused:
                scope[CLOSE] = True
            finally:                    # read and thrown away: given back whatever ends the reading (Codex, Lot 4 r1)
                self._bodies -= box[0]
        if self._held < self.limits.waiting:
            self._held += 1
            try:
                await self._sleep(self.limits.wait_s)
            finally:
                self._held -= 1
        else:
            scope[CLOSE] = True
        await JSONResponse({"error": "rate_limited", "outcome": "not_started"}, status_code=429,
                           headers={"Retry-After": str(wait)})(scope, receive, send)

    # ------------------------------------------------------------------------------------------ body and answers
    @staticmethod
    def _body_wanted(scope) -> None:
        connection = scope.get(CONNECTION)
        if connection is not None:
            connection.decided()

    def _counted(self, receive, declared: int | None, box: list):
        """``receive``, the bytes of the body counted as they arrive, whatever was declared; ``box[0]``: those added to
        the total of the guard, which the caller takes back."""
        size, whole, deadline = 0, False, self._clock() + self.limits.body_timeout_s

        async def counted():
            nonlocal size, whole
            if whole:                       # what comes next is the disconnection: no bound
                return await receive()
            message = None
            with anyio.move_on_after(max(0.0, deadline - self._clock())):
                message = await receive()
            if message is None or message.get("more_body", False) and self._clock() >= deadline:
                raise _BodyRefused(408, "request_timeout")
            if message["type"] == "http.request":
                fresh = len(message.get("body", b""))
                size += fresh
                whole = not message.get("more_body", False)
                if size > self.limits.body_bytes:
                    raise _BodyRefused(413, "payload_too_large")
                if declared is not None and (size > declared or whole and size != declared):
                    raise _BodyRefused(400, "Contradictory body length")
                if self._bodies + fresh > self.limits.bodies_bytes:
                    raise _BodyRefused(429, "rate_limited")
                self._bodies += fresh
                box[0] += fresh
            return message
        return counted

    def _private(self, scope, send):
        """No answer is ever stored by a cache nor has its type guessed, refusals included; each one is counted."""
        async def private(message):
            if message["type"] == "http.response.start":
                headers, transformed = [], b""
                for key, value in message.get("headers", ()):
                    if key.lower() == b"cache-control":
                        transformed = b", no-transform" if b"no-transform" in value.lower() else b""    # SSE
                    elif key.lower() != b"x-content-type-options":
                        headers.append((key, value))
                if scope.get(CLOSE):
                    headers.append((b"connection", b"close"))
                message = {**message, "headers": [*headers, (b"cache-control", b"no-store" + transformed),
                                                  (b"x-content-type-options", b"nosniff")]}
                if self._metrics is not None:
                    self._metrics.http(scope["path"], message["status"])
            await send(message)
        return private

    def _refused(self, status: int, error: str) -> JSONResponse:
        self._count({400: "contradictory_headers", 429: "bodies"}.get(status, error))
        return JSONResponse({"error": error, "outcome": "not_started"}, status_code=status,
                            headers={"Retry-After": "1"} if status == 429 else None)

    def _count(self, reason: str) -> None:
        """Counted, and said in the log at most once per ``NOTICE_EVERY_S``: an agent in a loop never floods it."""
        if self._metrics is not None:
            self._metrics.refused(reason)
        self._refusals += 1
        now = self._clock()
        if now - self._noticed >= NOTICE_EVERY_S:
            logger.warning("HTTP requests refused or slowed by the guard: %d since the last notice (now: %s)",
                           self._refusals, reason)
            self._refusals, self._noticed = 0, now
