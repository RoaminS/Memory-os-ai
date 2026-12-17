"""stdio → streamable-HTTP relay to the shared memory-os-v4 server (``memory-os-relay``).

For stdio-only MCP clients (Claude Desktop) and for clients that would otherwise need the bearer token in a
plain-text config (Claude Code ``.mcp.json``, Codex): the relay reads the token file on every (re)connection.

Lifecycle: ONE owner task opens, uses and closes the upstream connection (AnyIO task groups and cancel scopes
must be exited by the task that entered them). Handlers send requests to the owner through a channel; requests
are serialized. On a transport failure the owner closes the connection in its own task and reconnects for the next
request.

Mutations are never replayed: if the connection drops during a tool call, the server may already have applied it,
so the relay reports an *uncertain result* instead of risking a duplicate write. Tool listing (read-only) is
retried once after reconnecting.

4.4.0 (Lot 3, MCP App SEP-1865; D9, D24, arbitrages A2, A3, A17):

- The relay applies the gate of ``memory_os_v4.mcp_app`` for ITS downstream client, whose stdio session knows the
  capability (the stateless HTTP upstream never does and lists everything, A3): ``tools/list`` is
  ``mcp_app.present_tools(upstream catalog, ui)``, ``resources/list`` is empty for a client without the exact
  ``io.modelcontextprotocol/ui`` announcement (``mcp_app.present_resources(False)``), the very function of the stdio
  server. ``tools/call`` and ``resources/read`` are served to every client (the gate is a presentation).
- Resources are READS: ``resources/list``, ``resources/templates/list`` and ``resources/read`` are relayed through
  ``Relay.control`` (bounded, replayed once after a lost connection), never through ``DurableRelay.call``: no
  journal, no preflight, never an "uncertain" outcome. An error ANSWERED by the server (``McpError``) is final: passed
  through (an absent method as a definitive refusal), never retried, never a reconnection. They are relayed only when
  the upstream declares ``resources`` (a 4.3.x server does not: the methods do not exist here either).
- The relay declares ``resources`` and the UI extension downstream only if the upstream does; it never announces the
  extension upstream (the stateless upstream would forget it at the next request, and the relay connects before its
  client exists). Other extensions and ``experimental`` are never copied. The ``_meta`` of tool RESULTS is not relayed
  in 4.4.0 (no producer; deferred, A17).

4.4.0 (Lot 5, SSH bridge V1 hardened; contract Chantier 4, D13; arbitrages P1-P7):

- Timing (P3): six variables of the relay process, validated together before anything is contacted
  (``settings.RelayTiming``; refusal with the NAMES only, exit 2), never in ``quickstart.RELAY_ENV``:
  ``MEMORY_V4_RELAY_CONNECT_TIMEOUT_S`` (3), ``_CONTROL_TIMEOUT_S`` (4), ``_CALL_TIMEOUT_S`` (300, 1-3600),
  ``_RECONNECT_ATTEMPTS`` (4), ``_BACKOFF_BASE_S`` (0.25), ``_BACKOFF_MAX_S`` (2). Every upstream request is bounded
  twice by ``CALL_TIMEOUT_S``: its hand-over to the HTTP transport (``_BoundedWrite``, owner-annulation-1: in ``mcp``
  1.30.0 the hand-over is outside the session's read timeout, and an upstream that slips a ``ping`` into an answer then
  holds the POST of the client's answer to it would hold every later hand-over for ever), then its answer
  (``ClientSession(read_timeout_seconds=CALL_TIMEOUT_S)``): at most 2 x ``CALL_TIMEOUT_S`` for one request (600 s
  with the defaults), then ``OWNER_CLOSE_S`` to leave the connection. The 408 of either bound is ``call_timeout``, the
  session treated as lost: a mutation is never replayed (a 408 during its preflight, at its hand-over, its answer or
  the catalog read that validates it: not sent, ``preflight_unavailable``; once the mutation itself is being handed
  over: uncertain); a read is replayed once. A hand-over held on the connection ends it after the request in progress
  even when that request absorbed the 408 and was answered (cr3, C2: the read of the receipt of a refused
  compare-and-set mutation; ``_Connection.stuck``): the next request reconnects. Through a tunnel the listener always
  accepts, so without these bounds a call could wait forever. One tool call chains several upstream requests
  (cr2-complement): the probe (bounded as a whole by ``CALL_TIMEOUT_S``, ``_verify_request``), the call, and the
  catalog read by which the SDK validates a result
  (``ClientSession._validate_tool_result``: ``tools/list`` when the tool is missing from the session's catalog); a
  journaled mutation (``DurableRelay``), its preflight then the mutation (or the read of the receipt of a
  ``request_id`` already journaled), each with that catalog read, plus the read of the receipt of a compare-and-set
  mutation whose answer is not a success. On an established connection: at most 5 x ``CALL_TIMEOUT_S`` for a call
  that is neither a journaled mutation nor a control read (``Relay.control``: bounded as a whole by
  ``CONTROL_TIMEOUT_S``), 8 x for a journaled mutation, 12 x for such a compare-and-set mutation; a read replayed once
  adds 4 x, ``OWNER_CLOSE_S`` and a reconnection sequence (served without a second probe). A reconnection sequence
  triggered by a request other than a control read (cr3, C3) costs, for each attempt, its connection
  (``CONNECT_TIMEOUT_S``), its probe (``CALL_TIMEOUT_S``: a probe that fails before that bound leads to the next
  attempt) and its exit (``OWNER_CLOSE_S``), plus the pauses: at most 4 x (3 + 300 + 5) + 1.75 = 1233.75 s with the
  defaults; a read replayed once thus lasts at most 1500 + 5 + 1233.75 + 1200 = 3938.75 s when it was first sent on an
  established connection, and at most 5 + 1233.75 + 1200 + 5 + 1233.75 + 1200 = 4877.5 s when it first waited for its
  own reconnection sequence (cr3-complement: the exit of the connection found lost, the sequence, the read served
  without a second probe, then the exit, the sequence and the replay). With an unchanged token file: a rotation seen
  before a request is sent (``req.rotations``) adds an exit and a sequence, at most once per request (a second one for
  the same request: nothing sent); a read replayed once is two requests (its first sending and its replay, each a new
  ``_Request``), so it may pay two rotations (cr3-contre).
- Coded answers (r1-borne-get-2): the HTTP client (``auth.http_client``) asks for ``Accept-Encoding: identity`` and
  refuses, at its headers, an answer that declares another content coding (the memory server never compresses; httpx
  would decode it synchronously, without a cap): the request fails as a lost transport (``upstream_unavailable``).
  The volume of an answer sent in plain text is not capped (the SDK reads an answer whole): bounded only by the
  upstream's throughput within these bounds (Point B).
- Bounded reconnection (P3): the first connection, then the next request after a failure, run up to
  ``RECONNECT_ATTEMPTS`` attempts with a progressive pause (``backoff_delays``; capped, "equal" jitter from
  ``_jitter``; the pause is ``_backoff_wait``, cut short when the request is abandoned). Lazy as before: no background
  loop. A definitive code (token, authentication, ``host_rejected``, ``identity_changed``) stops at once, and so does a
  reconnection probe that spent the whole ``CALL_TIMEOUT_S`` of the request that triggered it. When the sequence
  fails, the request that triggered it and every request already queued are answered "nothing was sent".
- Identity (P1, P2): ``UpstreamIdentity`` = ``serverInfo`` (name, version) + ``store_instance_id``, held by ONE
  in-memory ``UpstreamState``. At each connection: a ``serverInfo`` other than the reference locks WITHOUT any further
  request; otherwise the probe ``probe_store_identity`` (``tools/call memory_request_status {}``, contract ``l3-v2``,
  a read without receipt) runs before anything is served, bounded by ``CONTROL_TIMEOUT_S`` (at the first connection,
  or for a control read that triggered the reconnection) or by ``CALL_TIMEOUT_S`` (any other request that triggered
  it: a busy server holds that request as long as an established connection would). Then, because HTTP is stateless
  and the TCP pool reconnects silently (a restarted server, another ``ssh`` target, another service on the port), the
  same probe runs on the same session BEFORE every request the owner serves (bound: ``CONTROL_TIMEOUT_S`` for a
  control read, ``CALL_TIMEOUT_S`` otherwise), except a journaled mutation, whose preflight already attests the store
  and is compared to the verified identity (``DurableRelay``), and the catalog prefetch (``tools/list`` reads no store:
  descriptors of the session, every tool call is probed). A failed probe: "nothing was sent" (``identity_unverified``);
  another store: ``identity_changed``, locked until the client restarts. ``serverInfo`` (its version included) is
  compared at each CONNECTION only: a server restarted in another version on the same store while the relay stays
  connected (stateless HTTP keeps the session) is served until the relay's next reconnection.
- Residual windows, not seen: a TCP reconnection between the probe and the request it precedes (a read would be
  served by the new upstream); and, for a journaled mutation, between its preflight (one POST, answered by the
  verified store) and the mutation itself (another POST, after a journal scan and two fsyncs): a mutation that reaches
  another store in that window is APPLIED there and journaled ``completed`` under the verified identity; the next probe
  locks the relay (``identity_changed``). Closing it needs the server (an expected-store header, 4.5.0).
- Start (P5): fail-closed. If the bounded sequence cannot verify an upstream (an upstream without ``l3-v2``
  included), the relay does not start (``cannot reach <url>: <code>``, exit 1). Worst case, however slowly the
  upstream answers or holds its answers: the wait of ``start_upstream`` (the sequence's bound plus
  ``STARTUP_MARGIN_S``) plus ``OWNER_CLOSE_S`` (the processing of what it sends comes on top: plain-text answers are not
  size-capped, see above).
- Leaving a connection (cr1c): the owner leaves EVERY connection (a refused probe, a lost transport, a token
  rotation, a failed attempt, the end of the channel) within ``OWNER_CLOSE_S``: a cancel scope entered before the
  connection's ``AsyncExitStack``, its deadline set as the body ends (never earlier: an idle connection or a long
  request is never cut by it). An upstream that answers with an ``Mcp-Session-Id`` and then drips the answer to the
  closing ``DELETE`` never holds the next request: it delays it by that bound at most before its bounded sequence,
  and each attempt of that sequence that fails against such an upstream adds that bound at most (its own exit); a
  control read (``Relay.control``: ``memory_status``, the status of a journaled request, the resource methods),
  bounded by ``CONTROL_TIMEOUT_S`` (4 s by default, below the 5 s of ``OWNER_CLOSE_S``), may end ``control_timeout``
  while the owner is still leaving (``sent`` False, stage ``queued``: reading again is safe). At the first connection,
  an upstream without ``l3-v2`` that holds its ``DELETE`` is refused ``identity_unverified`` as P5 says (not
  ``connect_timeout``), unless it also drips its answers so that the attempts and their exits outlast the wait of
  ``start_upstream``. Cutting an exit never replaces the exception of the connection, whatever its class (the same
  answers, ``sent`` and ``stage`` as before; any other ``BaseException`` leaves the owner as with a free exit), nor
  cuts a journal write (none is awaited there).
- Stop: when ``serve`` is done with its upstream (a failed start, or the end of its stdio session), its owner task
  leaves the connection (the ``DELETE`` that ends the MCP session, the HTTP client) within ``OWNER_CLOSE_S``, a
  deadline on ``serve``'s task group (as ``memory-os-admin ui`` and ``bridge verify`` do): an upstream that drips the
  answer to that ``DELETE`` cannot hold the relay. Nothing journaled is cut by it: every journal write is a synchronous
  append (no await to cancel); a failed start has no journal; after a session, the deadline is set once the journal is
  closed and every handler has ended (the SDK cancels those still running when stdin ends), so a call still with the
  owner then is already abandoned (``_guarded``).
- Codes (P4): ``identity_changed``, ``identity_unverified``, ``host_rejected`` (HTTP 421: the Host check of the server
  is never relaxed, D13: the same port number on both ends of a tunnel), ``connect_timeout``, ``call_timeout``, in
  addition to the codes of 4.3.1. One wiring helper (P6): ``start_upstream``.
- Unchanged: mutations are never replayed; the journal (format, states, allow-list); ``RELAY_ENV``.
"""

from __future__ import annotations

import contextlib
import copy
import functools
import json
import logging
import random
import sys
import unicodedata
from contextlib import AsyncExitStack
from dataclasses import dataclass, field, fields, replace
from datetime import timedelta
from typing import Any, Awaitable, Callable

import anyio
import mcp.types as types
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import McpError

from .. import branding, mcp_app
from .auth import SecretFileError, http_client, read_token
from .durable_relay import DurableRelay, PreflightRefusal, MUTATIONS
from .settings import OpsSettings, RelayTiming, RelayTimingError, relay_timing_refusal

UNCERTAIN = (
    "memory-os relay: uncertain result, the connection was lost during the call. Do not repeat the "
    "mutation until its status is resolved: an empty search does not prove it was not applied."
)
UNAVAILABLE = "memory-os relay: the memory server is unreachable; nothing was sent."
# 4.4.0 (Lot 5): a READ lost twice (sent both times, no answer): never the "uncertain" text of mutations.
READ_INTERRUPTED = ("memory-os relay: the read was interrupted twice and is unavailable for now; reads change nothing, "
                    "so reading again is safe.")
# 4.4.0 (Lot 5, D13): HTTP 421, the server's Host check (never relaxed): a tunnel with two different port numbers.
HOST_REJECTED_HINT = ("through an SSH tunnel, use the SAME port number on both ends (8766 on both ends if 8765 is taken "
                      "locally: memory-os-admin bridge prepare --port 8766); the server's Host check is never relaxed")
HOST_REJECTED = ("memory-os relay: the memory server refused the Host of this connection (HTTP 421): "
                 + HOST_REJECTED_HINT + "; nothing was sent.")
# 4.4.0 (A17): the two answers of a relayed resource method that did not succeed. Fixed texts: a code, never content.
RESOURCE_METHOD_ABSENT = (
    "memory-os relay: the memory server does not offer {method}; this is definitive: nothing was changed and "
    "retrying will not help (server older than 4.4.0 or without MCP App resources).")
RESOURCE_READ_FAILED = (
    "memory-os relay: {code}: {method} was not answered; resource reads change nothing, so reading again later is "
    "safe.")
# The JSON-RPC errors that the CLIENT side of ``mcp`` 1.30.0 synthesizes for a lost transport, as opposed to an
# answer of the server: the stream closed (shared/session.py, CONNECTION_CLOSED), a read timeout (shared/session.py,
# 408; and the relay's own 408 of a hand-over, ``_BoundedWrite``), an HTTP 404 "Session terminated"
# (client/streamable_http.py, 32600). To review at any upgrade of ``mcp``.
TRANSPORT_ERROR_CODES = frozenset({types.CONNECTION_CLOSED, 408, 32600})

Operation = Callable[[ClientSession], Awaitable[Any]]
CATALOG_PREFETCH_TIMEOUT_S = 5.0

# 4.4.0 (Lot 5, P3): the effective bounds, module constants read at each use (the tests monkeypatch them); their
# defaults are ``RelayTiming()``; ``configure`` sets them once per process from the validated environment.
_DEFAULT_TIMING = RelayTiming()
CONNECT_TIMEOUT_S = _DEFAULT_TIMING.connect_timeout_s      # initialize of one attempt
CONTROL_TIMEOUT_S = _DEFAULT_TIMING.control_timeout_s      # a control read (Relay.control); the connection probe
CALL_TIMEOUT_S = _DEFAULT_TIMING.call_timeout_s            # every upstream request (session read timeout)
RECONNECT_ATTEMPTS = _DEFAULT_TIMING.reconnect_attempts    # attempts of one bounded sequence
BACKOFF_BASE_S = _DEFAULT_TIMING.backoff_base_s
BACKOFF_MAX_S = _DEFAULT_TIMING.backoff_max_s
# Not configurable (values of 4.3.1): the TCP liveness watch of an operation in flight.
PORT_PROBE_TIMEOUT_S = 2
LIVENESS_INTERVAL_S = 1.0
LIVENESS_REFUSALS = 2
# ``start_upstream`` waits for the first verified connection at most the sequence's own bound plus this margin.
STARTUP_MARGIN_S = 5.0
# THE bound of leaving a connection (the closing ``DELETE`` of the MCP session is bounded by nothing else): the owner
# leaves each of its connections within it, whatever the reason (``owner``), and ``serve`` done with its upstream (a
# failed start, the end of its stdio session) bounds its owner task by it (a deadline on the task group).
# ``memory-os-admin ui`` (``admin_ui``) and ``bridge verify`` (``ssh_bridge``) import it: one value, never redefined.
OWNER_CLOSE_S = 5.0

# 4.4.0 (Lot 5, P4): the codes a connection attempt can end with, besides the codes of 4.3.1.
CONNECT_CODES = frozenset({"connect_timeout", "host_rejected", "identity_unverified"})
# No further attempt in a sequence after these: retrying cannot help (or must not happen).
DEFINITIVE_CODES = frozenset({"token_missing", "token_invalid", "authentication_rejected", "host_rejected",
                              "identity_changed"})
PROBE_TOOL = "memory_request_status"
PROBE_MAX_TEXT = 64 * 1024
STORE_ID_MAX = 200
# Stages of a request (``_Request.stage``): queued, connecting, probe (the store is being verified: the request itself
# is not sent), sent, answered. "Sent" is said only of the last two.
SENT_STAGES = frozenset({"sent", "answered"})


def configure(timing: RelayTiming) -> None:
    """Set the bounds of this process (one relay per process: stdio relay, ``memory-os-admin ui``, ``bridge``)."""
    global CONNECT_TIMEOUT_S, CONTROL_TIMEOUT_S, CALL_TIMEOUT_S, RECONNECT_ATTEMPTS, BACKOFF_BASE_S, BACKOFF_MAX_S
    CONNECT_TIMEOUT_S, CONTROL_TIMEOUT_S = timing.connect_timeout_s, timing.control_timeout_s
    CALL_TIMEOUT_S, RECONNECT_ATTEMPTS = timing.call_timeout_s, timing.reconnect_attempts
    BACKOFF_BASE_S, BACKOFF_MAX_S = timing.backoff_base_s, timing.backoff_max_s


def current_timing() -> RelayTiming:
    """The bounds in effect (module constants), for the local report and the startup wait."""
    return RelayTiming(CONNECT_TIMEOUT_S, CONTROL_TIMEOUT_S, CALL_TIMEOUT_S, RECONNECT_ATTEMPTS, BACKOFF_BASE_S,
                       BACKOFF_MAX_S)


def configure_from_env(environ=None) -> RelayTiming:
    """Validate the six variables and configure this process (``RelayTimingError`` names the invalid ones; nothing
    is contacted). For ``memory-os-relay``, ``memory-os-admin ui`` and ``bridge verify``: the same validation."""
    timing = RelayTiming.from_env(environ)
    configure(timing)
    return timing


def backoff_delays(attempts: int, base: float, cap: float, draws) -> tuple:
    """Pure. The pauses before attempts 2..N: ``c_k = min(cap, base * 2**(k-2))``, ``d_k = c_k/2 + u_k*c_k/2`` with
    ``u_k`` = ``draws[k-2]`` in [0, 1] ("equal" jitter): ``c_k/2 <= d_k <= c_k``, so the whole wait stays below the sum
    of the caps (1.75 s with the defaults)."""
    delays = []
    for k in range(2, int(attempts) + 1):
        cap_k = min(cap, base * 2 ** (k - 2))
        draw = min(max(float(draws[k - 2]), 0.0), 1.0)
        delays.append(cap_k / 2 + draw * cap_k / 2)
    return tuple(delays)


# Injection points (tests): the jitter draw and the pause (instantaneous and recorded in the tests, never a real sleep).
_jitter = random.SystemRandom().random


async def _backoff_wait(delay: float, abandoned: anyio.Event | None) -> None:
    """The pause before an attempt; cut short when the request that triggered the sequence is abandoned."""
    with anyio.move_on_after(delay):
        if abandoned is None:
            await anyio.sleep_forever()
        else:
            await abandoned.wait()


# --------------------------------------------------------------------------- identity (P1, P2: one state, one probe)
class RelayConnectError(ConnectionError):
    """A connection attempt that did not reach a verified upstream; nothing was sent. ``code``: ``connect_timeout``,
    ``host_rejected`` or ``identity_unverified``. Fixed text: never a received value."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(f"{code}: nothing was sent")


class IdentityChanged(RuntimeError):
    """The upstream is not the one verified first: locked until the client restarts (the prefix ``identity_changed:``
    is what ``_identity_changed`` and the callers detect)."""

    def __init__(self, reason: str = "restart the client after operator review"):
        super().__init__(f"identity_changed: {reason}")


@dataclass(frozen=True)
class UpstreamIdentity:
    """What a relay verifies of its upstream: ``serverInfo`` (name, version, from initialize) and the opaque
    ``store_instance_id`` (the lineage of ONE store, attested by ``memory_request_status``). Frozen; equality over
    EVERY field: a field added in 4.5.0 (e.g. a principal) enters the comparison without another change. ``None`` as
    store id: not probed (a ``serverInfo`` that already differed)."""
    server_name: str | None
    server_version: str | None
    store_instance_id: str | None

    def as_dict(self) -> dict:
        return {item.name: getattr(self, item.name) for item in fields(self)}


def valid_store_id(value) -> bool:
    """THE validator of a ``store_instance_id`` (relay, preflight, bridge): a string of 1 to 200 characters without
    any control, format, surrogate, private-use, unassigned, line or paragraph separator character. Opaque otherwise
    (no uuid assumption: only its creation guarantees uuid4 hex)."""
    return (isinstance(value, str) and 1 <= len(value) <= STORE_ID_MAX
            and not any(unicodedata.category(c)[0] == "C" or unicodedata.category(c) in ("Zl", "Zp") for c in value))


def _probe_body(result) -> dict | None:
    if getattr(result, "isError", True) is not False:
        return None
    data = getattr(result, "structuredContent", None)
    if data is None:
        text = "".join(c.text for c in (getattr(result, "content", None) or ()) if isinstance(c, types.TextContent))
        if len(text) > PROBE_MAX_TEXT:
            return None
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            return None
    return data if isinstance(data, dict) else None


async def probe_store_identity(session) -> str:
    """THE store probe: ``tools/call memory_request_status {}`` on ``session`` as it is (no journal, no preflight, no
    request_id: a READ without receipt, contract ``l3-v2``, the same request for every server since 4.0.5). Accepted
    only when the result is not an error, is a JSON object (structured content, else its text of at most 64 KiB),
    ``ok`` is True, ``contract`` is ``l3-v2``, ``replay_permitted`` is False and ``store_instance_id`` passes
    :func:`valid_store_id`; other keys are ignored. Returns the id; raises :class:`RelayConnectError`
    (``identity_unverified``) otherwise. Not bounded here: the caller bounds it (the owner: ``CONTROL_TIMEOUT_S`` at
    a connection)."""
    data = _probe_body(await session.call_tool(PROBE_TOOL, {}))
    if (data is None or data.get("ok") is not True or data.get("contract") != "l3-v2"
            or data.get("replay_permitted") is not False or not valid_store_id(data.get("store_instance_id"))):
        raise RelayConnectError("identity_unverified")
    return data["store_instance_id"]


class UpstreamState:
    """THE identity state of one relay process (P2), in memory only: nothing persisted, nothing journaled. Written by
    the owner; read by :class:`Relay`, ``DurableRelay`` (the mutation preflight compares its store to
    :attr:`store_instance_id`) and the bridge (:attr:`identity` after a verified connection, no second probe).

    ``identity``: the reference, fixed by the first verified connection; ``locked``: another upstream was seen
    (``observed``), every request is refused until the client restarts; ``connected``: a verified connection is open;
    ``last_sequence``: the last bounded sequence (attempts, last code, pauses)."""

    def __init__(self) -> None:
        self.identity: UpstreamIdentity | None = None
        self.observed: UpstreamIdentity | None = None
        self.locked = False
        self.connected = False
        self.last_sequence: dict | None = None
        self.verifications = 0          # successful probes (connections and before requests)

    @property
    def store_instance_id(self) -> str | None:
        return None if self.identity is None else self.identity.store_instance_id

    def lock(self, observed: UpstreamIdentity) -> None:
        self.locked, self.observed, self.connected = True, observed, False

    def lock_store(self, store_instance_id) -> None:
        """Another store than the verified one (seen by a mutation preflight): lock."""
        if self.identity is not None:
            shown = store_instance_id if valid_store_id(store_instance_id) else None
            self.lock(replace(self.identity, store_instance_id=shown))

    def report(self) -> dict:
        """The local report (``connection.upstream``): RAM only, no request."""
        return {"state": "identity_changed" if self.locked else ("ready" if self.connected else "unavailable"),
                "identity": None if self.identity is None else self.identity.as_dict(),
                "observed_identity": None if self.observed is None else self.observed.as_dict(),
                "last_sequence": copy.deepcopy(self.last_sequence), "verifications": self.verifications,
                "timing": current_timing().as_dict()}


# ------------------------------------------------------------------------------------------------- the owner
@dataclass
class _Request:
    op: Operation
    reply: MemoryObjectSendStream = field(repr=False)
    rotations: int = 0
    abandoned: anyio.Event = field(default_factory=anyio.Event, repr=False)
    # 4.4.0 (Lot 5): where the request is (SENT_STAGES); whether the owner probes the store before it (every request
    # but a journaled mutation, whose preflight attests the store itself); a control read bounds that probe by
    # CONTROL_TIMEOUT_S, any other request by CALL_TIMEOUT_S.
    stage: str = "queued"
    verify: bool = True
    control: bool = False


class _Failed:
    def __init__(self, exc: BaseException, sent: bool, stage: str | None = None) -> None:
        self.exc, self.sent, self.stage = exc, sent, stage


async def _port_alive(settings: OpsSettings) -> bool:
    """TCP-level liveness: a busy server still completes the handshake; a dead one refuses it."""
    try:
        with anyio.fail_after(PORT_PROBE_TIMEOUT_S):
            stream = await anyio.connect_tcp("127.0.0.1" if "::1" not in settings.url else "::1", settings.port)
        await stream.aclose()
        return True
    except (OSError, TimeoutError):
        return False


# owner-annulation-1: the text of the relay's own 408 (a fixed text: never a received value).
HAND_OVER_TIMEOUT = ("memory-os relay: a message was not handed to the HTTP transport within "
                     "MEMORY_V4_RELAY_CALL_TIMEOUT_S (the upstream holds an earlier message)")


class _BoundedWrite:
    """The write stream of the owner's ``ClientSession`` with every hand-over to the transport bounded
    (owner-annulation-1). In ``mcp`` 1.30.0 ``BaseSession.send_request`` hands its message over BEFORE the read
    timeout starts, through a rendezvous (buffer 0) with the transport's ``post_writer``, which POSTs INLINE every
    message that is not a request (a notification; the session's answer to a server request, ``ping`` included): an
    upstream that slips a ``ping`` into an answer, then holds the POST of the client's answer to it, holds every later
    hand-over for ever (httpx bounds each read only; the TCP watch of ``_guarded`` sees a listener that accepts).

    Each ``send`` is bounded by ``CALL_TIMEOUT_S`` (read at each use):

    - a message of the owner (a request: its op, a probe, a preflight, ``initialize``; a notification) not handed over
      within it raises ``McpError`` 408 (:data:`HAND_OVER_TIMEOUT`) while handling the ``TimeoutError``: ``error_code``
      gives ``call_timeout`` (``connect_timeout`` during ``initialize``, ``_open``), and the owner treats the session
      as lost: the request answered, the connection left within ``OWNER_CLOSE_S``, the next request reconnects; also
      when the op absorbed the 408 and answered (cr3, C2: ``stuck``, read by the owner after each answer). A
      mutation is never replayed: a preflight not handed over means the mutation was not sent (``DurableRelay``:
      ``preflight_unavailable``, "No mutation sent on this attempt"); the mutation itself not handed over is
      "outcome uncertain" (a cancelled hand-over is no proof: anyio may hand the message over as the deadline fires);
      a read is replayed once;
    - an ANSWER of the session's receive loop (``JSONRPCResponse``, ``JSONRPCError``: to a ``ping``, or the error of
      a server request it does not serve) not handed over within it is dropped: the receive loop goes on, nothing is
      raised in the session's task group and nothing is logged; the owner's own requests keep their bounds.

    ``close``, ``aclose`` and the async context are those of the stream (the session's receive loop closes it)."""

    def __init__(self, stream: MemoryObjectSendStream) -> None:
        self._stream = stream
        # cr3 (C2): a message of the owner was not handed over (the 408 below raised): the transport is held. The op
        # may absorb that 408 (``DurableRelay``: the read of the receipt of a refused compare-and-set mutation); the
        # owner reads this flag after each answer (``_Connection.stuck``) and leaves the connection.
        self.stuck = False

    async def send(self, item) -> None:
        try:
            with anyio.fail_after(CALL_TIMEOUT_S):
                await self._stream.send(item)
        except TimeoutError:
            message = getattr(getattr(item, "message", None), "root", None)
            if isinstance(message, (types.JSONRPCResponse, types.JSONRPCError)):
                return                    # an answer of the receive loop: dropped, the loop goes on
            self.stuck = True
            raise McpError(types.ErrorData(code=408, message=HAND_OVER_TIMEOUT)) from None   # context: TimeoutError

    def close(self) -> None:
        self._stream.close()

    async def aclose(self) -> None:
        await self._stream.aclose()

    async def __aenter__(self) -> "_BoundedWrite":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()


@contextlib.contextmanager
def silenced_logging():
    """No log record is emitted in this process while the block runs (``logging.disable``; the previous level is
    restored after): with nothing configured, the ``mcp`` SDK (its loggers and the root logger of
    ``mcp.shared.session``), httpx and asyncio would print on standard error (``logging.lastResort``) what an upstream
    sent (a traceback holding the bytes of an invalid answer). For ``memory-os-admin bridge`` (r1-borne-get-3: one JSON
    report, nothing on standard error); process-wide, so for a command, never for a long-lived service."""
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)


async def _guarded(op: Operation, session: ClientSession, settings: OpsSettings,
                   abandoned: anyio.Event | None = None) -> Any:
    """Run ``op``; abort it if the server stops accepting connections (the MCP client would otherwise wait
    forever for a response that will never come). Two consecutive refusals, 1 s apart, mean the server is gone.
    Through a tunnel the listener always accepts: there, ``CALL_TIMEOUT_S`` bounds each request of ``op`` twice: its
    hand-over to the transport (``_BoundedWrite``), then its answer (the session's read timeout)."""
    box: dict[str, Any] = {}

    async def run(scope: anyio.CancelScope) -> None:
        box["value"] = await op(session)
        scope.cancel()

    async def watch() -> None:
        refusals = 0
        while True:
            await anyio.sleep(LIVENESS_INTERVAL_S)
            refusals = 0 if await _port_alive(settings) else refusals + 1
            if refusals >= LIVENESS_REFUSALS:
                raise ConnectionError("memory server stopped accepting connections")

    async def cancelled() -> None:
        if abandoned is None:
            await anyio.sleep_forever()
        else:
            await abandoned.wait()
            raise TimeoutError("caller abandoned operation; outcome may be uncertain")

    async with anyio.create_task_group() as tg:
        tg.start_soon(run, tg.cancel_scope)
        tg.start_soon(watch)
        tg.start_soon(cancelled)
    return box["value"]


class _Connection(AsyncExitStack):
    """ONE connection of the owner: its exit stack (entered AND exited in the owner's task only) and ``hand_over``,
    the :class:`_BoundedWrite` of its session, set by :func:`_open` (a direct reference: no attribute of the SDK is
    read; None before ``_open``, or when a test replaces ``_open``)."""

    def __init__(self) -> None:
        super().__init__()
        self.hand_over: _BoundedWrite | None = None

    @property
    def stuck(self) -> bool:
        """cr3 (C2): a message of the owner was not handed over on this connection (its 408 raised), even if the op
        absorbed it and answered: the transport is held, the owner leaves after the request in progress."""
        return self.hand_over is not None and self.hand_over.stuck


async def _open(stack: _Connection, settings: OpsSettings, *,
                pinned_token: str | None = None) -> tuple[ClientSession, types.InitializeResult]:
    """One connection: the token file read (absent: ``token_missing``, nothing sent), the HTTP client, the session and
    its bounded ``initialize``. ``pinned_token`` (4.4.0, Lot 5: ``bridge verify`` only, through :func:`owner`): the
    token its caller read ONCE, sent as is; the token file is not read again."""
    if pinned_token is None:
        if read_token(settings.token_file) is None:
            raise SecretFileError("token_missing: nothing sent")
        client = await stack.enter_async_context(http_client(settings))
    else:
        if not pinned_token:      # cr6-verif: an empty pinned token is refused like an absent file
            raise SecretFileError("token_missing: nothing sent")
        client = await stack.enter_async_context(http_client(settings, pinned_token=pinned_token))
    read, write, _ = await stack.enter_async_context(streamable_http_client(settings.url, http_client=client))
    # 4.4.0 (P3): every request of this session is bounded; the SDK answers its own McpError 408 (call_timeout).
    # owner-annulation-1: and so is its hand-over to the transport (``_BoundedWrite``: the same 408), registered on
    # the connection (cr3, C2: the owner reads ``stack.stuck`` after each answer).
    stack.hand_over = _BoundedWrite(write)
    session = await stack.enter_async_context(
        ClientSession(read, stack.hand_over, read_timeout_seconds=timedelta(seconds=CALL_TIMEOUT_S)))
    try:
        with anyio.fail_after(CONNECT_TIMEOUT_S):
            init = await session.initialize()
    except TimeoutError:
        raise RelayConnectError("connect_timeout") from None
    except McpError as exc:
        # The session's own bound (CALL_TIMEOUT_S, valid below CONNECT_TIMEOUT_S) may end an unanswered initialize
        # first: still an accepted connection whose initialize is not answered, never a call (P4).
        if error_code(exc) == "call_timeout":
            raise RelayConnectError("connect_timeout") from None
        raise
    return session, init


async def _verify_connection(session, init, state: UpstreamState, *, settings: OpsSettings | None = None,
                             request: _Request | None = None) -> None:
    """At each connection, before anything is served: ``serverInfo`` against the reference (a difference locks
    WITHOUT any further request: nothing more is sent to an unexpected server), then the store probe (a probe that
    fails or does not attest: ``identity_unverified``), then the whole identity. The first verified connection fixes
    the reference.

    The probe's bound (P1): ``CONTROL_TIMEOUT_S`` at the first connection (no request) and when the ``request`` that
    triggered the connection is a control read; ``CALL_TIMEOUT_S`` for any other request (a busy server, its engine
    lock held by another client, makes it wait as long as an established connection would; when that whole bound is
    spent, the failure says so, ``call_bound_spent``, and the owner makes no further attempt: the request is answered
    "nothing was sent" once, never after N times its bound). With a request, the probe is also guarded (its
    abandonment, the TCP liveness watch)."""
    info = init.serverInfo
    name, version = getattr(info, "name", None), getattr(info, "version", None)
    reference = state.identity
    if reference is not None and (name, version) != (reference.server_name, reference.server_version):
        state.lock(UpstreamIdentity(name, version, None))
        raise IdentityChanged("server handshake changed; restart the client after operator review")
    bound = CONTROL_TIMEOUT_S if request is None or request.control else CALL_TIMEOUT_S
    try:
        with anyio.fail_after(bound):
            if request is None:
                store = await probe_store_identity(session)
            else:
                store = await _guarded(probe_store_identity, session, settings, request.abandoned)
    except RelayConnectError:
        raise
    except TimeoutError as exc:  # the bound itself (an abandonment comes as a group from ``_guarded``)
        failure = RelayConnectError("identity_unverified")
        failure.call_bound_spent = bound == CALL_TIMEOUT_S and request is not None and not request.control
        raise failure from exc
    except Exception as exc:  # an answered error, a malformed result, a lost port
        raise RelayConnectError("identity_unverified") from exc
    observed = UpstreamIdentity(name, version, store)
    if reference is None:
        state.identity = observed
    elif observed != reference:
        state.lock(observed)
        raise IdentityChanged("the upstream store changed; restart the client after operator review")
    state.verifications += 1


def _sole(exc: BaseException) -> BaseException:
    """``exc`` without the groups that wrap a single exception (a task group raises one even for one failure)."""
    while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
        exc = exc.exceptions[0]
    return exc


async def _verify_request(session, settings: OpsSettings, state: UpstreamState, req: _Request) -> _Failed | None:
    """The probe before a request, on the same session (P1): a silent TCP reconnection of the pool reaches whatever
    listens on the port now. None when the store is the verified one; otherwise the answer of the request, never sent:
    ``identity_unverified`` (or the transport's own code) when the probe fails, ``identity_changed`` (and the lock)
    for another store."""
    bound = CONTROL_TIMEOUT_S if req.control else CALL_TIMEOUT_S
    try:
        with anyio.fail_after(bound):
            store = await _guarded(probe_store_identity, session, settings, req.abandoned)
    except Exception as exc:
        inner = _sole(exc)                     # ``_guarded`` raises a task group's ExceptionGroup
        if isinstance(inner, ConnectionError):  # RelayConnectError and a lost port keep their own code
            exc = inner
        else:
            failure = RelayConnectError("identity_unverified")
            failure.__cause__ = exc
            exc = failure
        return _Failed(exc, sent=False, stage="probe")
    if state.identity is None or store != state.identity.store_instance_id:
        reference = state.identity or UpstreamIdentity(None, None, None)
        state.lock(replace(reference, store_instance_id=store))
        return _Failed(IdentityChanged("the upstream store changed; restart the client after operator review"),
                       sent=False, stage="probe")
    state.verifications += 1
    return None


async def _drain(requests: MemoryObjectReceiveStream, exc: BaseException) -> None:
    """After a failed sequence: every request ALREADY queued is answered "nothing was sent" without a new sequence
    of its own (an abandoned one is only closed)."""
    while True:
        try:
            req = requests.receive_nowait()
        except (anyio.WouldBlock, anyio.EndOfStream, anyio.ClosedResourceError):
            return
        if req.abandoned.is_set():
            await req.reply.aclose()
        else:
            await _reply(req, _Failed(exc, sent=False, stage="queued"))


async def owner(
    settings: OpsSettings,
    requests: MemoryObjectReceiveStream,
    ready: Callable[[types.InitializeResult | BaseException], None],
    *,
    state: UpstreamState | None = None,
    pinned_token: str | None = None,
) -> None:
    """Single owner of the upstream connection. ``ready`` is called once: with the initialize result of the first
    VERIFIED connection, or with the last error of the first bounded sequence (fail-closed, P5). After a failure, the
    next request triggers a bounded sequence (``RECONNECT_ATTEMPTS`` attempts, progressive pauses) before it is served;
    if the sequence fails, that request and every request already queued are answered "unavailable" (nothing was
    sent). ``state`` (P2): the identity state shared with :class:`Relay` and ``DurableRelay`` (private when None).

    Invariant (non-replay): only a request whose op has not started (stages queued, connecting, probe) is carried from
    an attempt to the next; an op runs at most once per request; nothing here re-runs an op.

    Every connection is left within ``OWNER_CLOSE_S`` (its exit cut past it, its outcome unchanged; the deadline set
    as its body ends, never cutting the body): a server that holds the closing ``DELETE`` never holds the next
    request; it delays it by that bound at most before its sequence, plus that bound at most for each attempt of the
    sequence that fails against it (a control read may end ``control_timeout`` meanwhile: module docstring). A
    connection whose hand-over was held (``_Connection.stuck``, cr3), even if the op absorbed it, is left once the
    request in progress is answered.

    ``pinned_token`` (4.4.0, Lot 5: ``bridge verify`` only, through :func:`start_upstream`): the token its caller read
    ONCE, sent at every connection and reconnection (``_open``); the token file is never read here, so there is no
    rotation to see. Default (None: ``serve``, ``memory-os-admin ui``): the file is read at each connection and before
    each request (an atomic rotation: reconnect before the request, never replay)."""
    state = UpstreamState() if state is None else state
    first = True
    carry: _Request | None = None  # received, not yet sent upstream
    async with requests:
        while True:
            if not first:
                if carry is None:
                    carry = await _next_or_none(requests)
                if carry is None:
                    return  # channel closed: relay shutting down
                if carry.abandoned.is_set():
                    await carry.reply.aclose()
                    carry = None
                    continue
                if state.locked:  # no connection, no network: restart the client
                    await _reply(carry, _Failed(IdentityChanged(), sent=False, stage="connecting"))
                    carry = None
                    continue
                carry.stage = "connecting"
            attempts = max(1, int(RECONNECT_ATTEMPTS))
            delays = backoff_delays(attempts, BACKOFF_BASE_S, BACKOFF_MAX_S, [_jitter() for _ in range(attempts - 1)])
            sequence: dict[str, Any] = {"attempts": 0, "code": None, "delays_s": []}
            state.last_sequence = sequence
            failure: BaseException | None = None
            abandoned = False
            for number in range(attempts):
                if number:
                    if carry is not None and carry.abandoned.is_set():
                        abandoned = True
                        break
                    sequence["delays_s"].append(delays[number - 1])
                    await _backoff_wait(delays[number - 1], None if carry is None else carry.abandoned)
                    if carry is not None and carry.abandoned.is_set():
                        abandoned = True
                        break
                sequence["attempts"] = number + 1
                verified = False
                inflight: _Request | None = None  # sent upstream, no answer yet
                leaving = False                   # the channel closed: the relay is shutting down
                raised: BaseException | None = None  # what the body raised (never a cancellation), kept past a cut
                # 4.4.0 (Lot 5, cr1c): every exit of this connection (normal or not: a refused probe, a lost transport,
                # a rotation, a failed attempt, the end) is bounded by OWNER_CLOSE_S: the DELETE that ends the MCP
                # session is bounded by nothing else (httpx bounds each read only). The scope is entered BEFORE the
                # stack, so the stack's task groups nest inside it (LIFO); its deadline is set as the body ends, so
                # it never cuts the body itself. Cutting the exit never replaces the body's exception, whatever its
                # class (re-raised below: an ``Exception`` into the same ``except``, any other one out of the owner, as
                # with a free exit) nor its ``return``; a cancellation is never kept as the body's exception, and one
                # from outside (``serve``, ``memory-os-admin ui``, ``bridge verify``) is not caught by this scope
                # (anyio: a cancelled parent is seen).
                close = anyio.CancelScope()
                try:
                    with close:
                        async with _Connection() as stack:  # entered AND exited in this task only
                            try:
                                if pinned_token is None:
                                    token = read_token(settings.token_file)
                                    session, init = await _open(stack, settings)
                                else:
                                    token = pinned_token
                                    session, init = await _open(stack, settings, pinned_token=pinned_token)
                                await _verify_connection(session, init, state, settings=settings, request=carry)
                                verified, failure = True, None
                                sequence["code"] = None
                                state.connected = True
                                if first:
                                    first = False
                                    ready(init)
                                verified_for = carry  # served right after the connection probe: no second probe
                                while True:
                                    req, carry = ((carry, None) if carry is not None
                                                  else (await _next_or_none(requests), None))
                                    if req is None:
                                        leaving = True
                                        return  # channel closed: relay shutting down
                                    if req.abandoned.is_set():
                                        await req.reply.aclose()
                                        continue
                                    carry = req  # not sent; preserve across token validation failure.
                                    if state.locked:
                                        raise IdentityChanged()
                                    if pinned_token is None and read_token(settings.token_file) != token:
                                        if req.rotations >= 1:
                                            raise ValueError("Token changed repeatedly; nothing sent")
                                        req.rotations += 1
                                        break  # atomic token rotation: reconnect before the next request, never replay.
                                    if req.verify and req is not verified_for:
                                        req.stage = "probe"
                                        refused = await _verify_request(session, settings, state, req)
                                        if refused is not None:
                                            carry = None
                                            await _reply(req, refused)
                                            break  # leave this connection (same task); the next request reconnects
                                    verified_for = None
                                    carry = None
                                    inflight = req
                                    req.stage = "sent"
                                    try:
                                        result = await _guarded(req.op, session, settings, req.abandoned)
                                    except Exception as exc:  # transport failure while the request was in flight
                                        inflight = None
                                        await _reply(req, _Failed(exc, sent=True, stage="sent"))
                                        break  # leave the stack here (same task); reconnect on the next request
                                    inflight = None
                                    req.stage = "answered"
                                    await _reply(req, result)
                                    if stack.stuck:
                                        # cr3 (C2): a hand-over held on this connection, absorbed by the op (the
                                        # receipt read of a refused compare-and-set mutation): the transport is
                                        # held; leave (OWNER_CLOSE_S), the next request reconnects.
                                        break
                            except BaseException as exc:
                                if not isinstance(exc, anyio.get_cancelled_exc_class()):
                                    raised = exc
                                raise
                            finally:
                                close.deadline = anyio.current_time() + OWNER_CLOSE_S
                    if close.cancelled_caught:  # the exit was cut at its bound: the body's outcome stands
                        if raised is not None:
                            raise raised
                        if leaving:
                            return  # channel closed: relay shutting down
                except Exception as exc:  # connection lost (transport task group failed), or could not (re)connect
                    state.connected = False
                    if verified:  # it served, then failed: answer now; the NEXT request starts a new sequence
                        if inflight is not None:  # the transport died under an in-flight request: uncertain
                            await _reply(inflight, _Failed(exc, sent=True, stage="sent"))
                        if carry is not None:
                            await _reply(carry, _Failed(exc, sent=False, stage=carry.stage))
                            carry = None
                        break
                    failure = exc
                    sequence["code"] = error_code(exc)
                    if (sequence["code"] in DEFINITIVE_CODES or state.locked
                            or getattr(_sole(exc), "call_bound_spent", False) is True):
                        break  # retrying cannot help, must not happen, or the request's whole call bound is spent
                    continue
                state.connected = False
                break  # the connection closed normally (rotation, or a failure already answered)
            if failure is None:
                continue
            if first:  # fail-closed (P5): the relay does not start without a verified upstream
                ready(failure)
                return
            if carry is not None:
                if carry.abandoned.is_set():
                    await carry.reply.aclose()
                else:
                    await _reply(carry, _Failed(failure, sent=False, stage="connecting"))
                carry = None
            if not abandoned:
                await _drain(requests, failure)


async def _next_or_none(requests: MemoryObjectReceiveStream) -> _Request | None:
    try:
        return await requests.receive()
    except (anyio.EndOfStream, anyio.ClosedResourceError):
        return None


async def _reply(req: _Request, value: Any) -> None:
    try:
        async with req.reply:
            await req.reply.send(value)
    except (anyio.BrokenResourceError, anyio.ClosedResourceError):
        pass


def _identity_changed(exc):
    return "identity_changed" in str(exc) or any(_identity_changed(e) for e in getattr(exc, "exceptions", ()))


def error_code(exc):
    """Stable redacted diagnostics, including nested transport exception groups."""
    import httpx
    if _identity_changed(exc):
        return "identity_changed"
    if isinstance(exc, RelayConnectError) and exc.code in CONNECT_CODES:
        return exc.code
    if isinstance(exc, SecretFileError):
        return "token_missing" if str(exc).startswith("token_missing:") else "token_invalid"
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403):
        return "authentication_rejected"
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 421:
        return "host_rejected"
    # 4.4.0 (P3): the 408 the SDK raises from ITS OWN read timeout (the session's CALL_TIMEOUT_S), or the relay's own
    # 408 of a hand-over (``_BoundedWrite``, the same bound): raised while handling the TimeoutError. A 408 of another
    # origin stays a lost transport. To review at any upgrade of ``mcp``.
    if isinstance(exc, McpError) and exc.error.code == 408 and isinstance(exc.__context__, TimeoutError):
        return "call_timeout"
    if isinstance(exc, TimeoutError):
        return "control_timeout"
    for child in getattr(exc, "exceptions", ()):
        code = error_code(child)
        if code != "upstream_unavailable":
            return code
    return "upstream_unavailable"


def _tagged(exc: BaseException, error: dict) -> BaseException:
    """The relay's error of THIS call on the exception itself (``relay_error``): ``last_error`` is shared by the
    concurrent handlers."""
    exc.relay_error = dict(error)
    return exc


class Relay:
    """Handler-side facade: submit an operation to the owner and wait for its result."""

    # 4.4.0 (Lot 5): the owner probes the store before each request; ``DurableRelay`` says ``verify=False`` for a
    # journaled mutation, whose preflight attests the store (a transport without this attribute is not asked).
    verifies_store = True

    def __init__(self, send: MemoryObjectSendStream, *, state: UpstreamState | None = None) -> None:
        self._send = send
        self.state = state
        self.last_error = None
        self.handshake = None

    @property
    def control_timeout_s(self):
        return CONTROL_TIMEOUT_S

    def upstream_report(self) -> dict | None:
        return None if self.state is None else self.state.report()

    async def aclose(self) -> None:
        """Close the channel: the owner then leaves its connection in its own task."""
        await self._send.aclose()

    async def control(self, op: Operation) -> Any:
        """Bound only control reads, not slow searches or mutations. Cancellation
        wakes the owner even if a silent upstream still accepts TCP connections."""
        track: dict[str, _Request] = {}
        try:
            with anyio.fail_after(CONTROL_TIMEOUT_S):
                return await self._submit(op, replay=True, control=True, track=track)
        except TimeoutError:
            request = track.get("request")
            stage = "queued" if request is None else request.stage
            self.last_error = {"code": "control_timeout", "sent": stage in SENT_STAGES, "stage": stage,
                               "replay_permitted": False}
            raise _tagged(RuntimeError("control_timeout: no mutation replay; inspect local request status"),
                          self.last_error) from None

    async def submit(self, op: Operation, *, replay: bool, verify: bool = True) -> Any:
        return await self._submit(op, replay=replay, verify=verify)

    async def _submit(self, op: Operation, *, replay: bool, verify: bool = True, control: bool = False,
                      track: dict | None = None) -> Any:
        for attempt in (0, 1):
            reply_send, reply_recv = anyio.create_memory_object_stream(1)
            request = _Request(op, reply_send, verify=verify, control=control)
            if track is not None:
                track["request"] = request
            try:
                await self._send.send(request)
                async with reply_recv:
                    value = await reply_recv.receive()
            finally:
                request.abandoned.set()
            if not isinstance(value, _Failed):
                self.last_error = None
                return value
            code = error_code(value.exc)
            error = {"code": code, "sent": value.sent, "stage": value.stage, "replay_permitted": False}
            self.last_error = error
            if not value.sent:
                if _identity_changed(value.exc):
                    raise _tagged(RuntimeError("identity_changed: restart the client after operator review"),
                                  error) from value.exc
                text = HOST_REJECTED if code == "host_rejected" else UNAVAILABLE
                raise _tagged(RuntimeError(f"{code}: {text}"), error) from value.exc
            if not replay:
                raise _tagged(RuntimeError(UNCERTAIN), error) from value.exc
            if attempt == 1:
                raise _tagged(RuntimeError(f"{code}: {READ_INTERRUPTED}"), error) from value.exc
        raise AssertionError("unreachable")


class SessionToolCatalog:
    """Session-bound descriptors, not a claim that the upstream is reachable.

    MCP clients (and the server SDK) can list tools while validating a LOCAL
    status result. That path must never queue an upstream request, even when a
    mutation is in flight. New upstream capabilities require a new client session.
    """

    def __init__(self) -> None:
        self._tools: list[types.Tool] = []

    async def prefetch(self, relay: Relay) -> None:
        try:
            with anyio.move_on_after(CATALOG_PREFETCH_TIMEOUT_S):
                # 4.4.0 (Lot 5): ``verify=False``: ``tools/list`` reads no store (the server answers it without its
                # engine), so the store probe, which takes the engine lock, would only let a busy server empty the
                # session's catalog; the connection that serves it was verified, and every tool call is probed. (A
                # transport without ``verifies_store`` is not asked, as in ``DurableRelay``.)
                verify = {"verify": False} if getattr(relay, "verifies_store", False) is True else {}
                result = await relay.submit(lambda session: session.list_tools(), replay=True, **verify)
                self._tools = [tool.model_copy(deep=True) for tool in result.tools
                               if tool.name != "memory_request_status"]
        except Exception:
            # Preserve a previous valid snapshot if a refresh ever fails. Never
            # catch cancellation or advertise invented upstream capabilities.
            pass

    def tools(self, ui: bool = False) -> list[types.Tool]:
        """The catalog as THIS downstream client may see it (4.4.0, A2): ``mcp_app.present_tools`` of the snapshot,
        the very gate of the stdio server; closed by default (no UI tool, no UI ``_meta``)."""
        from ..models import RequestStatusIn
        # Always own this descriptor: an upstream outputSchema could reject the
        # relay-local unresolved inventory, which has a different response shape.
        local = types.Tool(name="memory_request_status",
                           description="Local unresolved calls; no automatic replay. Available during upstream outages.",
                           inputSchema=RequestStatusIn.model_json_schema(), icons=branding.tool_icons())
        return mcp_app.present_tools([tool.model_copy(deep=True) for tool in self._tools], ui) + [local]

    def names(self) -> frozenset[str]:
        """The UNFILTERED names of the session catalog (upstream snapshot and the local status tool), whatever a client
        is shown: for compatibility checks (``memory-os-admin ui``: ``mcp_app.APP_TOOLS`` must be offered upstream)."""
        return frozenset(tool.name for tool in self._tools) | {"memory_request_status"}

    def brief_contract(self):
        for tool in self._tools:
            if tool.name == "memory_session_brief" and tool.outputSchema is None:
                props = tool.inputSchema.get("properties", {})
                formats = props.get("wire_format", {}).get("enum", [])
                return {"legacy", *(["compact_v2"] if "compact_v2" in formats else [])}, "budget_tokens" in props
        return {"legacy"}, False

    def mutation_client_supported(self, name):
        return any(tool.name == name and 'client_provenance' in tool.inputSchema.get('properties', {}) for tool in self._tools)

    # Compatibility for existing callers of the 4.0.7 catalog API.
    fact_client_supported = mutation_client_supported

    def brief_client_supported(self):
        return any(tool.name == 'memory_session_brief' and 'client_id' in tool.inputSchema.get('properties', {})
                   for tool in self._tools)


# ------------------------------------------------------------------ 4.4.0 (Lot 3, A17): resources, relayed as reads
@dataclass(frozen=True)
class _UpstreamError:
    """An error ANSWERED by the server to a read: the connection is sound, the answer is final (no reconnection, no
    replay, ``last_error`` untouched)."""
    error: types.ErrorData


def _server_answer(call: Operation) -> Operation:
    """``call`` as an owner operation whose server-answered ``McpError`` is a VALUE (:class:`_UpstreamError`); a lost
    transport (``TRANSPORT_ERROR_CODES``, any other exception) still raises: the owner's reconnection path."""
    async def operation(session: ClientSession) -> Any:
        try:
            return await call(session)
        except McpError as exc:
            if exc.error.code in TRANSPORT_ERROR_CODES:
                raise
            return _UpstreamError(exc.error)
    return operation


async def relay_read(relay: Relay, call: Operation, *, method: str) -> Any:
    """One READ relayed upstream through ``Relay.control`` (bounded, replayed once after a lost connection), never
    journaled. Returns the server's result. Raises ``McpError`` only: the server's own error (an absent method as the
    definitive :data:`RESOURCE_METHOD_ABSENT`), or -32603 :data:`RESOURCE_READ_FAILED` with the relay's stable code
    when nothing was answered; never the "uncertain" text of mutations. Cancellation is never caught."""
    try:
        value = await relay.control(_server_answer(call))
    except Exception:
        code = (relay.last_error or {}).get("code") or "upstream_unavailable"
        raise McpError(types.ErrorData(code=types.INTERNAL_ERROR,
                                       message=RESOURCE_READ_FAILED.format(code=code, method=method))) from None
    if isinstance(value, _UpstreamError):
        if value.error.code == types.METHOD_NOT_FOUND:
            raise McpError(types.ErrorData(code=types.METHOD_NOT_FOUND,
                                           message=RESOURCE_METHOD_ABSENT.format(method=method)))
        raise McpError(value.error)
    return value


def upstream_offers_resources(init: types.InitializeResult) -> bool:
    return init.capabilities.resources is not None


def upstream_ui_extension(init: types.InitializeResult) -> dict | None:
    """The upstream's declaration of the UI extension (a copy), only when it also offers resources; None otherwise.
    An allow-list of ONE extension: the relay cannot relay the methods of any other one."""
    if not upstream_offers_resources(init):
        return None
    extensions = init.capabilities.model_dump(by_alias=True).get("extensions")
    value = extensions.get(mcp_app.UI_EXTENSION) if isinstance(extensions, dict) else None
    return copy.deepcopy(value) if isinstance(value, dict) else None


def initialization_options(server: Server, init: types.InitializeResult) -> InitializationOptions:
    """What the relay declares downstream: the SDK's capabilities of the handlers registered (``resources`` only when
    relayed, ``subscribe``/``listChanged`` False: neither is relayed), plus the UI extension as the upstream declares
    it, if it does. ``experimental`` and other extensions are never copied."""
    options = server.create_initialization_options()
    extension = upstream_ui_extension(init)
    if extension is not None:
        options.capabilities = options.capabilities.model_copy(
            update={"extensions": {mcp_app.UI_EXTENSION: extension}})
    return options


def _downstream_ui(server: Server) -> bool:
    """The gate for the request being served: the exact UI announcement of the downstream client (stdio: one client
    per relay process). Closed when unknown: the relay is never a stateless transport, nothing is delegated here."""
    try:
        params = server.request_context.session.client_params
    except LookupError:
        return False
    return params is not None and mcp_app.client_supports_ui(params.capabilities)


def _page(request) -> types.PaginatedRequestParams | None:
    """The downstream cursor only: the request's ``_meta`` (progress token...) is never copied upstream."""
    cursor = request.params.cursor if request.params is not None else None
    return types.PaginatedRequestParams(cursor=cursor) if cursor is not None else None


def register_resources(server: Server, relay: Relay) -> None:
    """``resources/list`` (gated, A2), ``resources/templates/list`` and ``resources/read`` relayed as reads.

    Raw request handlers, results returned as the server sent them (``uri`` of each content, exact ``mimeType``,
    ``_meta``, any extra field, ``nextCursor``): the ``read_resource`` decorator of ``mcp`` 1.30.0 would rebuild each
    content with the requested uri and a default ``text/plain`` type, the templates decorator would drop the cursor."""

    async def list_resources(request: types.ListResourcesRequest) -> types.ServerResult:
        if not _downstream_ui(server):
            return types.ServerResult(types.ListResourcesResult(resources=mcp_app.present_resources(False)))
        params = _page(request)
        return types.ServerResult(await relay_read(relay, lambda session: session.list_resources(params=params),
                                                   method="resources/list"))

    async def list_resource_templates(request: types.ListResourceTemplatesRequest) -> types.ServerResult:
        params = _page(request)
        return types.ServerResult(await relay_read(
            relay, lambda session: session.list_resource_templates(params=params), method="resources/templates/list"))

    async def read_resource(request: types.ReadResourceRequest) -> types.ServerResult:
        uri = request.params.uri
        return types.ServerResult(await relay_read(relay, lambda session: session.read_resource(uri),
                                                   method="resources/read"))

    server.request_handlers[types.ListResourcesRequest] = list_resources
    server.request_handlers[types.ListResourceTemplatesRequest] = list_resource_templates
    server.request_handlers[types.ReadResourceRequest] = read_resource


async def start_upstream(settings: OpsSettings, group, *, journal: bool = True, client_label: str | None = None,
                         owner_task=None, ready_timeout_s: float | None = None, pinned_token: str | None = None):
    """THE wiring of an upstream (P6), for ``serve`` (the stdio relay), ``memory-os-admin ui`` and ``bridge verify``:
    one :class:`UpstreamState`, the owner started in ``group`` (``owner_task``, default :func:`owner`, called as
    ``owner_task(settings, requests, ready, state=state)``), then the first verified connection awaited at most
    ``ready_timeout_s`` (default: the bound of a whole sequence, ``current_timing().startup_bound_s()``, plus
    ``STARTUP_MARGIN_S``; past it: ``connect_timeout``).

    Returns ``(relay, durable, state, init)``. On failure ``init`` is the exception (``error_code`` gives its code),
    ``relay`` and ``durable`` are None and the channel is already closed (the owner has nothing to serve). Otherwise
    ``relay`` is a :class:`Relay` sharing ``state`` (with ``handshake``), ``durable`` a ``DurableRelay`` (journal label
    ``client_label``; None when ``journal`` is False: no journal at all, as ``bridge verify`` needs) and ``state.identity``
    the verified :class:`UpstreamIdentity`. The caller closes: ``durable.close()`` then ``await relay.aclose()``, then
    bounds the owner's exit (in a ``finally``: ``group.cancel_scope.deadline`` at most ``OWNER_CLOSE_S`` ahead).

    ``pinned_token`` (4.4.0, Lot 5: ``bridge verify`` only): the token its caller read ONCE, handed to the owner
    (``owner_task(..., state=state, pinned_token=...)``), which sends it at every (re)connection and never reads the
    token file; held by a closure, never by an object whose text shows it (a ``functools.partial`` would). Default
    (None): unchanged, the owner reads the file (``serve``, ``memory-os-admin ui``)."""
    send, receive = anyio.create_memory_object_stream(16)
    state = UpstreamState()
    box: dict[str, Any] = {}
    event = anyio.Event()

    def ready(value) -> None:
        if "value" not in box:  # once; a late answer after the wait gave up is ignored
            box["value"] = value
            event.set()

    task = owner if owner_task is None else owner_task
    if pinned_token is None:
        group.start_soon(functools.partial(task, state=state), settings, receive, ready)
    else:
        async def pinned_owner(*arguments) -> None:
            await task(*arguments, state=state, pinned_token=pinned_token)
        group.start_soon(pinned_owner, settings, receive, ready)
    bound = current_timing().startup_bound_s() + STARTUP_MARGIN_S if ready_timeout_s is None else ready_timeout_s
    with anyio.move_on_after(bound):
        await event.wait()
    if "value" not in box:
        box["value"] = RelayConnectError("connect_timeout")
    init = box["value"]
    if isinstance(init, BaseException):
        await send.aclose()
        return None, None, state, init
    relay = Relay(send, state=state)
    relay.handshake = {"name": init.serverInfo.name, "version": init.serverInfo.version}
    durable = None
    if journal:
        durable = (DurableRelay(relay, settings) if client_label is None
                   else DurableRelay(relay, settings, client_label=client_label))
    return relay, durable, state, init


async def serve(settings: OpsSettings) -> None:
    async with anyio.create_task_group() as tg:
        try:
            relay, durable, _state, init = await start_upstream(settings, tg)
            if not isinstance(init, BaseException):
                await _serve_stdio(relay, durable, init)  # closes the journal, then the channel, in its ``finally``
        finally:
            # After a failed start (P5) as after the stdio session: only the owner remains, leaving its connection in
            # its own task (the DELETE of the MCP session: httpx bounds each read only, an upstream that drips it would
            # hold it for ever).
            tg.cancel_scope.deadline = min(tg.cancel_scope.deadline, anyio.current_time() + OWNER_CLOSE_S)
    if isinstance(init, BaseException):  # fail-closed (P5); outside the task group: a clean exit 1, no traceback
        code = error_code(init)
        print(f"memory-os relay: cannot reach {settings.url}: {code}", file=sys.stderr)
        if code == "host_rejected":
            print(f"memory-os relay: {HOST_REJECTED_HINT}.", file=sys.stderr)
        raise SystemExit(1)


async def _serve_stdio(relay: Relay, durable: DurableRelay, init: types.InitializeResult) -> None:
    """The stdio server of the relay, over a verified upstream (``serve``)."""
    server = Server(init.serverInfo.name, version=init.serverInfo.version,
                    instructions=init.instructions,
                    website_url=branding.WEBSITE_URL, icons=branding.server_icons())

    catalog = SessionToolCatalog()
    # 4.4.0 (A17): fixed for the session, like the identity (a new upstream capability needs a new client session).
    resources = upstream_offers_resources(init)
    durable.resources = "relayed" if resources else "not_offered_upstream"
    durable.ui_extension = upstream_ui_extension(init) is not None

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return catalog.tools(_downstream_ui(server))

    if resources:
        register_resources(server, relay)

    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict):
        if name == 'memory_session_brief' and durable.brief_client_supported:
            arguments = brief_client_arguments(arguments, server.request_context.session.client_params.clientInfo)
        if name in MUTATIONS:
            arguments = mutation_client_arguments(
                name, arguments, server.request_context.session.client_params.clientInfo, catalog)
        try:
            res = await durable.call(name, arguments)
        except PreflightRefusal as exc:
            return types.CallToolResult(isError=True, structuredContent=exc.details,
                content=[types.TextContent(type="text", text=str(exc))])
        if res.isError:
            text = "\n".join(c.text for c in res.content if isinstance(c, types.TextContent))
            raise RuntimeError(text or f"{name} failed")
        if res.structuredContent is not None:
            return res.content, res.structuredContent
        return res.content

    try:
        await catalog.prefetch(relay)
        durable.brief_wire_formats, durable.brief_budget_supported = catalog.brief_contract()
        durable.brief_client_supported = catalog.brief_client_supported()
        async with stdio_server() as (r, w):
            await server.run(r, w, initialization_options(server, init))
    finally:
        durable.close()
        await relay.aclose()  # the owner exits its connection in its own task


def main() -> None:
    # 4.4.0 (P3): the six timing variables first, before the settings, the token or any network: names only, exit 2.
    try:
        configure_from_env()
    except RelayTimingError as exc:
        print(f"memory-os relay: refused: {relay_timing_refusal(exc.names)}", file=sys.stderr)
        raise SystemExit(2) from None
    anyio.run(serve, OpsSettings.from_env())


def task_owner_arguments(arguments, client_info, *, creation=True):
    """Downstream initialize data, never a model override or authentication claim."""
    result = dict(arguments or {})
    client = {'client_id': client_info.name[:200], 'client_version': client_info.version[:80]}
    if creation:
        result['owner'] = {**(result.get('owner') or {}), **client}
    result['client_provenance'] = client
    return result


def mutation_client_arguments(name, arguments, client_info, catalog):
    """Only send provenance accepted by the upstream schema; overwrite claimed authors.

    clientInfo is a declaration made by the downstream application, not an
    authenticated identity. Keep task ownership separate from mutation authorship.
    """
    result = dict(arguments or {})
    if name == 'memory_task_create':
        result['owner'] = {**(result.get('owner') or {}),
                           'client_id': client_info.name[:200], 'client_version': client_info.version[:80]}
    if name in MUTATIONS and catalog.mutation_client_supported(name):
        result['client_provenance'] = {'client_id': client_info.name[:200],
                                       'client_version': client_info.version[:80]}
    else:
        # A stale/model-supplied field must not break a legacy server's schema.
        result.pop('client_provenance', None)
    return result


def brief_client_arguments(arguments, client_info):
    """Do not trust a model override; initialize clientInfo is still declarative."""
    return {**(arguments or {}), 'client_id': client_info.name[:200]}


if __name__ == "__main__":
    main()
