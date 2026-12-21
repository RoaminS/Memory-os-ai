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

4.5.0 (Lot 2, decision D4): the stdio relay outlives its server. ``serve`` ONLY (``UpstreamState.resilient``);
``memory-os-admin ui`` and ``bridge verify`` keep everything above:

- P5 is repealed for TRANSIENT failures (:func:`transient`, the one definition): ``initialize`` is answered without an
  upstream (:func:`local_initialize`, at the first such failure, or after ``START_GRACE_S`` of silence), tools come from
  the local catalog, a call answers its code and "nothing was sent" (:func:`unavailable`; v5: with
  ``logical_status_required`` when the journals hold an earlier attempt of its request_id). Every other failure is
  closed as above: exit 1 at the start, and (v5) at the first such failure that comes before any verified connection
  of a session started without an upstream (:meth:`UpstreamState.end`); a refusal in a session once verified. A
  malformed HTTP answer is closed, a connection cut before the answer is transient (:func:`_disconnected`). v7: every
  failure of a connection is classified by :func:`judged`, with what the peer answered (:class:`_Answers`), whichever
  bound ended it; and the token file is read before the filter: absent or invalid, closed, whether somebody listens or
  not.
- The owner reconnects in the background (one attempt at a time, :class:`_Pauses`, ``Retry-After`` within
  ``RETRY_AFTER_MAX_S``; before the token is sent by ANY attempt, and on any new TCP connection of its HTTP client
  (:class:`_GuardedBackend`), :func:`_require_memory_server`, a filter and not a proof), reads the
  catalog at each verified connection (:func:`_read_catalog`: a failure there is a failed attempt, then a debt, never a
  loop nor the end of the session), and :class:`SessionView` sends ``notifications/tools/list_changed`` when the catalog or the availability
  changed.
- The same server name and store under another version is verified again entirely, then served.
- Residual window closed (with a server of 4.5.0): the journaled mutation names the store it is meant for
  (:func:`_expecting_store`, ``http_security``); an older server ignores it, and ``connection.expected_store`` says so.
- A refusal decided before any execution is final, never "uncertain": HTTP 429 and 413 (:func:`refused_call`), or an
  answer ``outcome: not_started`` proved by the same store (``DurableRelay._refusal``).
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
from urllib.parse import urlsplit

import anyio
import httpx
import mcp.types as types
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import McpError
from mcp.shared.message import SessionMessage

from .. import branding, http_security, mcp_app
from ..engine_errors import STORE_FAILURES, store_remedy
from .auth import SERVER_NAME, SecretFileError, http_client, read_token
from .durable_relay import DurableRelay, IdentityChanged, PreflightRefusal, MUTATIONS, STORE_NOT_OPEN, unserved
from .settings import OpsSettings, RelayTiming, RelayTimingError, relay_timing_refusal

UNCERTAIN = (
    "memory-os relay: uncertain result, the connection was lost during the call. Do not repeat the "
    "mutation until its status is resolved: an empty search does not prove it was not applied."
)
UNAVAILABLE = "memory-os relay: the memory server is unreachable; nothing was sent."
# 4.5.0 (Lot 2): somebody ANSWERS, with an HTTP error: never called "unreachable".
ANSWERS_ERROR = "memory-os relay: the memory server answers with an error (HTTP {status}); nothing was sent."
NOT_READY = ("memory-os relay: the memory server is starting and its store is not open yet; nothing was sent. Try again "
             "in a few seconds.")
# 4.4.0 (Lot 5): a READ lost twice (sent both times, no answer): never the "uncertain" text of mutations.
READ_INTERRUPTED = ("memory-os relay: the read was interrupted twice and is unavailable for now; reads change nothing, "
                    "so reading again is safe.")
# 4.4.0 (Lot 5, D13): HTTP 421, the server's Host check (never relaxed): a tunnel with two different port numbers.
HOST_REJECTED_HINT = ("through an SSH tunnel, use the SAME port number on both ends (8766 on both ends if 8765 is taken "
                      "locally: memory-os-admin bridge prepare --port 8766); the server's Host check is never relaxed")
HOST_REJECTED = ("memory-os relay: the memory server refused the Host of this connection (HTTP 421): "
                 + HOST_REJECTED_HINT + "; nothing was sent.")
# 4.5.0 (Lot 2).
NOT_ANSWERED = "memory-os relay: the memory server did not answer in time; nothing was sent."
# 4.5.0 (Lot 2): the port answers, or answered once, but its store could not be attested: never called "unreachable".
UNVERIFIED = ("memory-os relay: the memory server on this port could not be verified (its store was not attested); "
              "nothing was sent.")
LIMITED = "memory-os relay: the memory server asks its clients to wait before they connect again; nothing was sent."
# The text of a request that was never sent, by its code (``UNAVAILABLE`` otherwise).
NOT_SENT_TEXTS = {"host_rejected": HOST_REJECTED, "upstream_not_ready": NOT_READY, "rate_limited": LIMITED,
                  "control_timeout": NOT_ANSWERED, "connect_timeout": NOT_ANSWERED, "identity_unverified": UNVERIFIED,
                  # 4.5.0 (Lot 5): the store is not served until an operator acts: never "starting, try again".
                  **{code: f"memory-os relay: {store_remedy(code)}; nothing was sent." for code in STORE_FAILURES}}
# 4.5.0 (Lot 2, v5): a mutation refused without any upstream while an earlier attempt with its request_id may have been
# executed (``unavailable``).
EARLIER_ATTEMPT = (" An earlier attempt with this request_id was sent and may have been executed: read "
                   "memory_request_status with the SAME request_id before any new attempt.")
# 4.5.0 (Lot 2, with the limits of Lot 4): an HTTP refusal decided before anything is executed (``REFUSED_STATUS``).
REFUSED = "memory-os relay: the memory server refused this request before running it; this attempt was not executed."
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

# 4.5.0 (Lot 2, D4), the stdio relay only (``serve``), not configurable: how long its start waits for the first
# connection attempt to say anything before the client is answered without an upstream; the pauses between the attempts
# made in the background while the upstream is away (doubled from the first to the second, "equal" jitter, for ever).
START_GRACE_S = 2.0
BACKGROUND_BASE_S = 0.5
BACKGROUND_MAX_S = 15.0
# A ``Retry-After`` (seconds) of a 429 or 5xx answer is respected up to this bound: no connection before it.
RETRY_AFTER_MAX_S = 60.0

# 4.4.0 (Lot 5, P4): the codes a connection attempt can end with, besides the codes of 4.3.1.
# 4.5.0 (Lot 2): ``upstream_not_ready``, the memory server answers but its store is not open yet.
# (Lot 5) ``STORE_FAILURES``: it answers that its store is not served until an operator acts. The relay outlives them too
# (transient for IT: it goes on as soon as the server is sound), but they are not in ``RETRYABLE_CODES``.
CONNECT_CODES = frozenset({"connect_timeout", "host_rejected", "identity_unverified", "upstream_not_ready"}) | STORE_FAILURES
# 4.5.0 (Lot 2): the server refused a request by its HTTP status, before any execution: never "uncertain".
REFUSED_STATUS = {413: "payload_too_large", 429: "rate_limited"}
REFUSED_CODES = frozenset(REFUSED_STATUS.values())
# 4.5.0 (Lot 2): the codes after which asking again may work without any change by the operator.
RETRYABLE_CODES = frozenset({"upstream_unavailable", "connect_timeout", "control_timeout", "call_timeout",
                             "upstream_not_ready", "rate_limited"})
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
    """A connection attempt that did not reach a verified upstream; nothing was sent. ``code``: one of
    ``CONNECT_CODES``. Fixed text: never a received value. ``transient`` (4.5.0, Lot 2): the upstream did not answer
    (or is starting), as opposed to an answer that does not attest a store; ``http_status``: that of the answer."""

    def __init__(self, code: str, *, transient: bool | None = None, http_status: int | None = None):
        self.code, self.http_status = code, http_status
        self.transient = (code in {"connect_timeout", "upstream_not_ready", *STORE_FAILURES} if transient is None
                          else transient)
        super().__init__(f"{code}: nothing was sent")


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
    (``identity_unverified``; 4.5.0: ``upstream_not_ready`` from a server that is opening its store, or the code of
    ``STORE_FAILURES`` it gives) otherwise. Not
    bounded here: the caller bounds it (the owner: ``CONTROL_TIMEOUT_S`` at
    a connection)."""
    data = _probe_body(await session.call_tool(PROBE_TOOL, {}))
    if data is not None and data.get("ok") is False and data.get("code") in STORE_NOT_OPEN:
        raise RelayConnectError(data["code"] if data["code"] in STORE_FAILURES else "upstream_not_ready")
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
    ``last_sequence``: the last bounded sequence (attempts, last code, pauses).

    4.5.0 (Lot 2): ``resilient`` (the stdio relay only, set before its owner starts): the owner outlives a transient
    unavailability, reconnects in the background and accepts another VERSION of the same server on the same store,
    verified again entirely. ``connections``: the verified connections so far; ``failures``: the attempts that failed;
    ``out``: the last attempt failed (nothing is verified now); ``attempted``: the first attempt is over;
    ``changed``: set, then replaced, at each verified connection and each reading of the catalog; ``catalog``: the tools
    last read; ``catalog_owed``: why the last reading failed, None when the catalog is up to date; ``not_before``: no
    connection before this time (``Retry-After``); ``ended`` (v5): the closed failure that ended a session started
    without any upstream, before any verified connection (``ending`` is then set)."""

    def __init__(self) -> None:
        self.identity: UpstreamIdentity | None = None
        self.observed: UpstreamIdentity | None = None
        self.locked = False
        self.connected = False
        self.last_sequence: dict | None = None
        self.verifications = 0          # successful probes (connections and before requests)
        self.resilient = self.answered = False      # ``answered``: the start was answered without any upstream
        self.connections = self.failures = 0
        self.out = False
        self.catalog: list | None = None
        self.catalog_owed: BaseException | None = None
        self.not_before = 0.0
        self.attempted = anyio.Event()
        self.changed = anyio.Event()
        # 4.5.0 (Lot 2, v5): the closed failure that ends a session started without any upstream (``end``).
        self.ended: BaseException | None = None
        self.ending = anyio.Event()

    def end(self, failure: BaseException) -> None:
        """P5 after a local start: the owner leaves, the stdio session ends, ``serve`` exits 1 with this code."""
        self.ended = failure
        self.ending.set()
        self.tell()

    def verified(self) -> None:
        self.connected, self.out = True, False
        self.connections += 1
        self.attempted.set()
        self.tell()

    def tell(self) -> None:
        self.changed.set()
        self.changed = anyio.Event()

    def attempt_failed(self) -> None:
        self.out = True
        self.failures += 1
        self.attempted.set()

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
        self.pending: set[int] = set()  # 4.5.0 (Lot 2, v8): the ids of the requests not answered yet (``_Answers``)
        # cr3 (C2): a message of the owner was not handed over (the 408 below raised): the transport is held. The op
        # may absorb that 408 (``DurableRelay``: the read of the receipt of a refused compare-and-set mutation); the
        # owner reads this flag after each answer (``_Connection.stuck``) and leaves the connection.
        self.stuck = False

    async def send(self, item) -> None:
        asked = getattr(getattr(item, "message", None), "root", None)
        if isinstance(asked, types.JSONRPCRequest):
            self.pending.add(asked.id)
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


class _Watched(httpx.AsyncByteStream):
    """The body of an answer, as it is: ``ended()`` is called when it is COMPLETE, never when it is cut or left."""

    def __init__(self, stream, ended: Callable[[], None]) -> None:
        self._stream, self._ended = stream, ended

    async def __aiter__(self):
        async for chunk in self._stream:
            yield chunk
        self._ended()

    async def aclose(self) -> None:
        await self._stream.aclose()


class _Answers:
    """4.5.0 (Lot 2, v7): the read stream of the owner's ``ClientSession``, and what it proves of the peer: ``invalid``
    once it ANSWERED something else than the JSON-RPC answer expected. The SDK turns every such answer into a silence (it
    hands what it cannot read to the session as an exception, drops the answer to another id, and the request waits for its
    bound) or into its own words for a lost connection (an error answered with one of their codes): the exception of the
    request alone never tells. Noted here, whatever bound ends the request; read by :func:`judged`.

    v8, by the requests still WAITING for their answer (``pending``: the integers the session gave them, taken out as they
    are answered). An answer to anything else is invalid: an id already answered, never sent, of another type (the SDK
    takes ``"1"`` for 1; ``strict``, the stdio relay, never hands such an answer to the session). A request of the server
    (``ping``) is not an answer, whatever its id. A request that the RELAY gave up keeps waiting here: its late answer is
    the answer to a request that was sent, no fault of the server. :meth:`seen` judges what never becomes a message: a
    complete HTTP answer without the answer in it."""

    def __init__(self, stream: MemoryObjectReceiveStream, pending: set[int], *, strict: bool) -> None:
        self._stream, self._pending, self._strict = stream, pending, strict
        self.invalid = False

    def note(self, item) -> bool:
        """Whether ``item`` may go to the session."""
        root = getattr(getattr(item, "message", None), "root", None)
        if isinstance(item, Exception):
            self.invalid = self.invalid or not transient(item)      # a connection cut while it was read is a cut
        elif isinstance(root, (types.JSONRPCResponse, types.JSONRPCError)):
            if type(root.id) is not int or root.id not in self._pending:
                self.invalid = True
                return not self._strict
            self._pending.discard(root.id)
            if isinstance(root, types.JSONRPCError) and root.error.code in (types.CONNECTION_CLOSED, 408):
                self.invalid = True
        return True

    async def seen(self, response) -> None:
        """A successful HTTP answer to a POST, before the SDK reads it. To a request: one JSON document that is the answer
        to THIS request (its raw ``id``, before any conversion), or events that hold it before they end; ``202`` and an
        empty body are no answer. To anything else (a notification, our answer to a ``ping``): ``202``, nothing more."""
        request = response.request
        if request.method != "POST" or not 200 <= response.status_code < 300:
            return
        sent = json.loads(request.content)
        asked = sent.get("id") if "method" in sent else None
        if asked is None or response.status_code == 202:
            self.invalid = self.invalid or (asked is None) != (response.status_code == 202)
            return
        kind = response.headers.get("content-type", "").lower()
        if kind.startswith("application/json"):
            try:
                answer = json.loads(await response.aread())         # the SDK then finds the body already read
                mine = (type(answer["id"]) is int and answer["id"] == asked and "method" not in answer
                        and ("result" in answer) != ("error" in answer))
            except (ValueError, KeyError, TypeError, RecursionError):
                mine = False
            self.invalid = self.invalid or not mine
        elif kind.startswith("text/event-stream"):
            def ended() -> None:
                self.invalid = self.invalid or asked in self._pending
            response.stream = _Watched(response.stream, ended)
        else:
            self.invalid = True

    async def receive(self):
        while True:
            item = await self._stream.receive()
            if self.note(item):
                return item

    def __aiter__(self) -> "_Answers":
        return self

    async def __anext__(self):
        try:
            return await self.receive()
        except anyio.EndOfStream:
            raise StopAsyncIteration from None

    async def aclose(self) -> None:
        await self._stream.aclose()

    async def __aenter__(self) -> "_Answers":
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
        self.guarded: Callable[[], bool] | None = None      # 4.5.0 (v5): see ``_open``
        self.address: str | None = None     # 4.5.0 (v6): the IP address that passed the filter of ``owner``
        self.answers: _Answers | None = None        # 4.5.0 (v7): what the peer answered; None as for ``hand_over``

    @property
    def answered_invalid(self) -> bool:
        """4.5.0 (v7): the peer answered something that is not the answer expected (:class:`_Answers`). The stdio relay
        only (``guarded``): ``memory-os-admin ui`` and ``bridge verify`` classify as in 4.4.0."""
        return self.guarded is not None and self.answers is not None and self.answers.invalid

    @property
    def stuck(self) -> bool:
        """cr3 (C2): a message of the owner was not handed over on this connection (its 408 raised), even if the op
        absorbed it and answered: the transport is held, the owner leaves after the request in progress."""
        return self.hand_over is not None and self.hand_over.stuck


@contextlib.contextmanager
def _expecting_store(client, store_instance_id: str):
    """4.5.0 (Lot 2): while the block runs, the requests of ``client`` name the store they are meant for
    (``http_security``): a server of 4.5.0 that serves another one refuses them before any execution (HTTP 412), an
    older server ignores the header. Around the journaled mutation only: its preflight and the probes must see which
    store answers."""
    client.headers[http_security.EXPECTED_STORE_HEADER] = http_security.store_digest(store_instance_id)
    try:
        yield
    finally:
        client.headers.pop(http_security.EXPECTED_STORE_HEADER, None)


class _GuardedBackend:
    """4.5.0 (Lot 2, v5): the network backend (httpcore) of the HTTP client that carries the token of the stdio relay.
    Every NEW TCP connection that client opens after its first one (the pool reconnects in silence when the server
    closed its keep-alive connection, whatever listens on the port now) is preceded by :func:`_require_memory_server`:
    another answer and nothing is written on that connection, the token never leaves. The first one follows the filter
    of the owner itself, made just before (:func:`owner`). ``known()``: as for that filter. v6: the connection goes to
    the very IP ``address`` that passed the filter (``localhost`` is two of them, with a listener each: the one that was
    filtered is not always the one a new resolution would reach)."""

    def __init__(self, inner, settings: OpsSettings, known: Callable[[], bool], address: str | None = None) -> None:
        self._inner, self._settings, self._known, self._address, self._first = inner, settings, known, address, True

    async def connect_tcp(self, host, *args, **kwargs):
        if self._first:
            self._first = False
        else:
            self._address = await _require_memory_server(self._settings, known=self._known())
        return await self._inner.connect_tcp(self._address or host, *args, **kwargs)

    async def connect_unix_socket(self, *args, **kwargs):     # never used by the relay (an http:// URL on loopback)
        raise RelayConnectError("identity_unverified")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def _guard_connections(client, settings: OpsSettings, known: Callable[[], bool], address: str | None = None) -> None:
    """Install :class:`_GuardedBackend` in ``client`` (httpx 0.28-0.29, httpcore 1.0: its transport's pool). A client
    that is not built as expected is refused before anything is sent: never a token without its guard."""
    import httpcore
    pool = getattr(getattr(client, "_transport", None), "_pool", None)
    if not isinstance(pool, httpcore.AsyncConnectionPool) or getattr(pool, "_network_backend", None) is None:
        raise RelayConnectError("identity_unverified")
    pool._network_backend = _GuardedBackend(pool._network_backend, settings, known, address)


async def _open(stack: _Connection, settings: OpsSettings, *,
                pinned_token: str | None = None) -> tuple[ClientSession, types.InitializeResult]:
    """One connection: the token file read (absent: ``token_missing``, nothing sent), the HTTP client, the session and
    its bounded ``initialize``. ``pinned_token`` (4.4.0, Lot 5: ``bridge verify`` only, through :func:`owner`): the
    token its caller read ONCE, sent as is; the token file is not read again. ``stack.guarded`` (4.5.0, v5: the stdio
    relay, set by :func:`owner`; true once a server was verified): every later TCP connection of this client is
    filtered (:class:`_GuardedBackend`). ``stack.answers`` (v7): what the peer answered (:func:`judged`)."""
    if pinned_token is None:
        if read_token(settings.token_file) is None:
            raise SecretFileError("token_missing: nothing sent")
        client = await stack.enter_async_context(http_client(settings))
    else:
        if not pinned_token:      # cr6-verif: an empty pinned token is refused like an absent file
            raise SecretFileError("token_missing: nothing sent")
        client = await stack.enter_async_context(http_client(settings, pinned_token=pinned_token))
    if getattr(stack, "guarded", None) is not None:     # 4.5.0 (v5): the stdio relay (``owner``)
        _guard_connections(client, settings, stack.guarded, stack.address)
    offered: list[bool] = []
    strict = getattr(stack, "guarded", None) is not None

    async def note(response) -> None:
        offered[:] = [response.headers.get(http_security.EXPECTED_STORE_CONTRACT_HEADER)
                      == http_security.EXPECTED_STORE_CONTRACT]
        if strict and stack.answers is not None:
            await stack.answers.seen(response)
    if client is not None:
        client.event_hooks = {**client.event_hooks, "response": [*client.event_hooks["response"], note]}
    read, write, _ = await stack.enter_async_context(streamable_http_client(settings.url, http_client=client))
    # 4.4.0 (P3): every request of this session is bounded; the SDK answers its own McpError 408 (call_timeout).
    # owner-annulation-1: and so is its hand-over to the transport (``_BoundedWrite``: the same 408), registered on
    # the connection (cr3, C2: the owner reads ``stack.stuck`` after each answer).
    stack.hand_over = _BoundedWrite(write)
    read = stack.answers = _Answers(read, stack.hand_over.pending, strict=strict)
    session = await stack.enter_async_context(
        ClientSession(read, stack.hand_over, read_timeout_seconds=timedelta(seconds=CALL_TIMEOUT_S)))
    # 4.5.0 (Lot 2), for ``DurableRelay`` only: the header of its mutations, and whether the server of the last answer
    # (the preflight, when it asks) enforces it.
    session.expecting_store = functools.partial(_expecting_store, client)
    session.expected_store_offered = lambda: bool(offered and offered[-1])
    session.answered_invalid = lambda: stack.answered_invalid       # for ``_verify_connection``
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
    WITHOUT any further request: nothing more is sent to an unexpected server; 4.5.0, a ``resilient`` state: another
    version under the same name is not a difference yet, the probe decides), then the store probe (a probe that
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
    if reference is not None and (name, version) != (reference.server_name, reference.server_version) and not (
            state.resilient and name == reference.server_name):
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
    except Exception as exc:  # the bound (this one or the session's own), an answered error, a malformed result, a lost port
        inner = _sole(exc)
        if isinstance(inner, RelayConnectError) and inner.code in {"upstream_not_ready", *STORE_FAILURES}:
            raise inner from exc
        failure = RelayConnectError("identity_unverified", transient=transient(exc))
        if isinstance(exc, TimeoutError) or error_code(exc) == "call_timeout":      # v7: the session's bound may come first
            # (An abandonment comes as a group from ``_guarded``: another code.)
            failure.call_bound_spent = bound == CALL_TIMEOUT_S and request is not None and not request.control
        raise failure from exc
    if getattr(session, "answered_invalid", lambda: False)():       # v8: attested, but among other answers: not trusted
        raise RelayConnectError("identity_unverified", transient=False)
    observed = UpstreamIdentity(name, version, store)
    if reference is None or (state.resilient and replace(observed, server_version=reference.server_version)
                             == reference):        # D4: the same store served by another version of the server
        state.identity = observed
    elif observed != reference:
        state.lock(observed)
        raise IdentityChanged("the upstream store changed; restart the client after operator review")
    state.verifications += 1


async def _read_catalog(session, settings: OpsSettings, state: UpstreamState) -> None:
    """4.5.0 (Lot 2): ``tools/list`` of a verified connection (it reads no store) into ``state.catalog``, within
    ``CATALOG_PREFETCH_TIMEOUT_S``. A server that does not list its tools must never cost the session its calls: when
    the reading fails, whatever the reason, the previous catalog stays (else this installation's own), the reading is
    OWED (``state.catalog_owed``) and the next connection is made without it; the owner pays it later, after growing
    pauses. A transport that did not survive (an HTTP refusal ends it, whatever its status) still fails here."""
    try:
        with anyio.fail_after(CATALOG_PREFETCH_TIMEOUT_S):
            answer = await _guarded(_server_answer(lambda s: s.list_tools()), session, settings)
    except TimeoutError as exc:         # the bound itself: the connection is sound
        state.catalog_owed = exc
        return
    except Exception as exc:
        state.catalog_owed = exc
        raise
    if not isinstance(answer, _UpstreamError):
        state.catalog = list(answer.tools)
    state.catalog_owed = None
    state.tell()


def _require_token(settings: OpsSettings) -> None:
    """4.5.0 (Lot 2, v7): the token file judged locally, before any network: absent, unsafe or malformed, it is the same
    closed failure as in 4.4.x. Its value is not kept: ``_open`` reads what it sends."""
    if read_token(settings.token_file) is None:
        raise SecretFileError("token_missing: nothing sent")


async def _require_memory_server(settings: OpsSettings, *, known: bool = True) -> str | None:
    """4.5.0 (Lot 2): before the token is sent by ANY attempt of the stdio relay (v5: the first one and those a call
    asks for too), ``GET /health`` WITHOUT the token must answer as the guard of a memory server does (HTTP 401
    ``Bearer``, ``ssh_bridge``). A FILTER, never a proof of identity: it keeps the token from a service that merely took
    the port, not from a process that imitates the guard (any local process can). Who answers is verified afterwards,
    by the store probe. Without it, a relay would hand its token to whatever listens on the port of a stopped server.

    Another answer: nothing was sent. ``known`` (a memory server was verified on this port before): the server may come
    back, the next attempt asks again (transient); otherwise it is another service on the port, closed (P5): v6, one that
    does not answer in HTTP too. Returns the IP address that answered (v6), the only one the token may go to."""
    from .ssh_bridge import _get_within

    host = urlsplit(settings.url).hostname or "127.0.0.1"
    peer: list[str] = []
    outcome, status, authenticate, _ = await _get_within(settings.port, CONNECT_TIMEOUT_S, None, False, peer=peer,
                                                         host=f"[{host}]" if ":" in host else host)
    if outcome == "timeout":
        raise RelayConnectError("connect_timeout")
    if outcome == "other":
        raise RelayConnectError("identity_unverified", transient=known)
    if outcome != "answered":
        raise ConnectionError("no memory server answers on the port; nothing was sent")
    if status >= 500 or status == 429:
        raise RelayConnectError("upstream_unavailable", transient=True, http_status=status)
    if status == 421:
        raise RelayConnectError("host_rejected")
    if status != 401 or not any(value.strip().lower().startswith("bearer") for value in authenticate):
        # Another service: nothing was sent to it. After a verified server, for now: the next attempt asks again.
        raise RelayConnectError("identity_unverified", transient=known)
    return peer[0] if peer else None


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
            failure = RelayConnectError("identity_unverified", transient=transient(exc))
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
    sent). 4.5.0 (Lot 2, D4), only with ``state.resilient`` (the stdio relay): a TRANSIENT failure (:func:`transient`)
    never ends the owner. ``ready`` gets the local handshake (:func:`local_initialize`) as soon as the first attempt
    fails that way, and while nobody asks for anything the owner tries again by itself, one attempt at a time, after
    growing pauses (``BACKGROUND_BASE_S`` to ``BACKGROUND_MAX_S``); a request always starts its own sequence at once.
    Every other failure is closed as before: no background attempt after it. Every failure of a connection has its
    pause, whatever the step it failed at. ``state`` (P2): the identity state shared with :class:`Relay` and
    ``DurableRelay`` (private when None).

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
    lost: BaseException | None = None  # 4.5.0: the transient failure that the background attempts try to end
    pauses, catalog_pauses = _Pauses(), _Pauses()
    verified_at = 0.0
    held_by: BaseException = ConnectionError()  # 4.5.0: the refusal that carried the ``Retry-After`` of ``not_before``

    def failed(exc: BaseException) -> None:
        """Every failure of a connection, whatever its step: the ``Retry-After`` it carries is noted."""
        nonlocal held_by
        hold = _retry_after(exc) if state.resilient else 0.0
        if hold:
            state.not_before, held_by = _now() + hold, exc

    async with requests:
        while True:
            background = False
            if not first or state.attempted.is_set():
                if carry is None and state.resilient and lost is not None and not state.locked:
                    received, carry = await _next_within(requests, max(pauses.after(lost), state.not_before - _now()))
                    background = not received
                elif carry is None:
                    carry = await _next_or_none(requests)
                if carry is None and not background:
                    return  # channel closed: relay shutting down
            if carry is not None:
                if carry.abandoned.is_set():
                    await carry.reply.aclose()
                    carry = None
                    continue
                if state.locked:  # no connection, no network: restart the client
                    await _reply(carry, _Failed(IdentityChanged(), sent=False, stage="connecting"))
                    carry = None
                    continue
                carry.stage = "connecting"
                hold = state.not_before - _now()
                if hold > BACKOFF_MAX_S:  # the server asked for more than a request may wait: answered at once
                    await _reply(carry, _Failed(held_by, sent=False, stage="connecting"))
                    carry = None
                    continue
                if hold > 0:
                    await _backoff_wait(hold, carry.abandoned)
            asked = carry is not None
            attempts = 1 if background else max(1, int(RECONNECT_ATTEMPTS))
            delays = backoff_delays(attempts, BACKOFF_BASE_S, BACKOFF_MAX_S, [_jitter() for _ in range(attempts - 1)])
            sequence: dict[str, Any] = {"attempts": 0, "code": None, "delays_s": []}
            state.last_sequence = sequence
            failure: BaseException | None = None
            lost = None
            abandoned = False
            for number in range(attempts):
                if number:
                    if carry is not None and carry.abandoned.is_set():
                        abandoned = True
                        break
                    delay = max(delays[number - 1], state.not_before - _now())
                    if delay > max(BACKOFF_MAX_S, delays[number - 1]):
                        break  # 4.5.0: ``Retry-After``: no further attempt in this sequence
                    sequence["delays_s"].append(delay)
                    await _backoff_wait(delay, None if carry is None else carry.abandoned)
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
                connection = _Connection()
                try:
                    with close:
                        async with connection as stack:     # entered AND exited in this task only
                            try:
                                if state.resilient:   # v5: every attempt, the first and those a call asks for
                                    # v7: the token first, a local reading: absent or invalid, it is a closed failure
                                    # whether somebody listens or not (P5, as in 4.4.x), at every attempt.
                                    _require_token(settings)
                                    stack.address = await _require_memory_server(settings, known=not first)
                                    stack.guarded = lambda: state.identity is not None      # read at each use (v6)
                                if pinned_token is None:
                                    token = read_token(settings.token_file)
                                    session, init = await _open(stack, settings)
                                else:
                                    token = pinned_token
                                    session, init = await _open(stack, settings, pinned_token=pinned_token)
                                await _verify_connection(session, init, state, settings=settings, request=carry)
                                if state.resilient and state.catalog_owed is None:
                                    await _read_catalog(session, settings, state)  # fails: a failed attempt, paused
                                verified, failure = True, None
                                sequence["code"] = None
                                verified_at = _now()
                                state.verified()
                                if first:
                                    first = False
                                    ready(init)
                                verified_for = carry  # served right after the connection probe: no second probe
                                while True:
                                    if carry is None and state.resilient and state.catalog_owed is not None:
                                        received, req = await _next_within(requests,
                                                                           catalog_pauses.after(state.catalog_owed))
                                        if not received:
                                            await _read_catalog(session, settings, state)
                                            if state.catalog_owed is None:
                                                catalog_pauses.reset()
                                            continue
                                    else:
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
                                            failed(refused.exc)
                                            carry, lost = None, judged(refused.exc, connection)
                                            refused.exc = lost
                                            await _reply(req, refused)
                                            break  # leave this connection (same task); the next request reconnects
                                    verified_for = None
                                    carry = None
                                    inflight = req
                                    req.stage = "sent"
                                    try:
                                        result = await _guarded(req.op, session, settings, req.abandoned)
                                    except Exception as exc:  # transport failure while the request was in flight
                                        inflight, lost = None, judged(exc, connection)
                                        failed(exc)
                                        _lock_on_mismatch(exc, state)
                                        await _reply(req, _Failed(exc, sent=True, stage="sent"))
                                        break  # leave the stack here (same task); reconnect on the next request
                                    inflight = None
                                    pauses.reset()  # it served: the next outage starts from the shortest pause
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
                    failed(exc)
                    _lock_on_mismatch(exc, state)
                    verdict = judged(exc, connection)
                    if verified:  # it served, then failed: answer now; the NEXT request starts a new sequence
                        lost = verdict
                        if _now() - verified_at >= BACKGROUND_MAX_S:
                            pauses.reset()  # it held; one that ends as soon as it is made keeps the pauses growing
                        if inflight is not None:  # the transport died under an in-flight request: uncertain
                            await _reply(inflight, _Failed(exc, sent=True, stage="sent"))
                        if carry is not None:
                            await _reply(carry, _Failed(verdict, sent=False, stage=carry.stage))
                            carry = None
                        break
                    failure = verdict
                    sequence["code"] = error_code(failure)
                    state.attempt_failed()
                    if first and state.resilient and not state.answered and transient(failure):
                        state.answered = True
                        ready(local_initialize())
                    if (sequence["code"] in DEFINITIVE_CODES or state.locked
                            or getattr(_sole(exc), "call_bound_spent", False) is True):
                        break  # retrying cannot help, must not happen, or the request's whole call bound is spent
                    continue
                state.connected = False
                break  # the connection closed normally (rotation, or a failure already answered)
            lost = failure if failure is not None else lost
            lost = lost if lost is not None and transient(lost) else None
            if failure is None:
                continue
            if first and not (state.resilient and state.answered):
                ready(failure)  # fail-closed (P5): the relay does not start without a verified upstream
                return
            # 4.5.0 (Lot 2, v5): started without any upstream, then a CLOSED failure before any verified connection (a
            # token refused, another service, an answer that is not the expected one): P5 holds, as at the start.
            late = first and not transient(failure)
            if carry is not None:
                if carry.abandoned.is_set():
                    await carry.reply.aclose()
                else:
                    await _reply(carry, _Failed(failure, sent=False, stage="connecting"))
                carry = None
            if (asked and not abandoned) or late:  # 4.5.0: one that came during an attempt nobody asked for has its own
                await _drain(requests, failure)    # sequence
            if late:
                state.end(failure)
                return


class _Pauses:
    """4.5.0 (Lot 2): the pauses between background attempts: ``BACKGROUND_BASE_S`` doubled up to ``BACKGROUND_MAX_S``,
    with the "equal" jitter of :func:`backoff_delays`; from the start again, ONCE per outage, when the server says that
    it is opening its store (it will not be long): failures of changing kinds never keep the pauses short."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.count, self.hurried = 0, False

    def after(self, failure: BaseException) -> float:
        if not self.hurried and error_code(failure) == "upstream_not_ready":
            self.count, self.hurried = 0, True
        self.count += 1
        cap = min(BACKGROUND_MAX_S, BACKGROUND_BASE_S * 2 ** min(self.count - 1, 16))
        return cap / 2 + min(max(float(_jitter()), 0.0), 1.0) * cap / 2


def _now() -> float:
    """The clock of the pauses (tests replace it)."""
    return anyio.current_time()


def _retry_after(exc: BaseException) -> float:
    """The ``Retry-After`` of a 429 or 5xx answer in ``exc``, in seconds, at most ``RETRY_AFTER_MAX_S``; 0.0 without one
    (a date is not read: the growing pauses apply)."""
    import httpx
    for leaf in _leaves(exc):
        if isinstance(leaf, httpx.HTTPStatusError) and (leaf.response.status_code == 429
                                                        or leaf.response.status_code >= 500):
            value = leaf.response.headers.get("retry-after", "").strip()
            if value.isascii() and value.isdigit():
                return min(float(value[:6]), RETRY_AFTER_MAX_S)
    return 0.0


async def _next_within(requests: MemoryObjectReceiveStream, delay: float) -> tuple[bool, _Request | None]:
    """``(True, request or None when the channel is closed)``, or ``(False, None)`` after ``delay`` without any."""
    with anyio.move_on_after(delay):
        return True, await _next_or_none(requests)
    return False, None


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


def _identity_changed(exc) -> bool:
    """By type (4.5.0): a text received from a server never reads as a change of identity."""
    return isinstance(exc, IdentityChanged) or any(_identity_changed(e) for e in getattr(exc, "exceptions", ()))


def _leaves(exc: BaseException):
    if isinstance(exc, BaseExceptionGroup):
        for child in exc.exceptions:
            yield from _leaves(child)
    else:
        yield exc


def _refused_status(exc: BaseException) -> int | None:
    """The HTTP status of the first answer refused by its status in ``exc``, or None."""
    import httpx
    return next((leaf.response.status_code for leaf in _leaves(exc) if isinstance(leaf, httpx.HTTPStatusError)), None)


def _answered_status(exc: BaseException) -> int | None:
    """The HTTP status of an error that the upstream ANSWERED, for the reader; None when nobody answered."""
    for leaf in _leaves(exc):
        if isinstance(leaf, RelayConnectError) and leaf.http_status is not None:
            return leaf.http_status
        if isinstance(leaf, McpError) and leaf.error.code == 32600:
            return 404                  # the SDK's own words for it ("Session terminated")
    return _refused_status(exc)


def _lock_on_mismatch(exc: BaseException, state: UpstreamState) -> None:
    """HTTP 412: the server says that it serves another store than the verified one (it does not say which)."""
    if _refused_status(exc) == 412 and state.identity is not None:
        state.lock(replace(state.identity, store_instance_id=None))


def judged(exc: BaseException, connection: _Connection) -> BaseException:
    """4.5.0 (Lot 2, v7): THE classification of a failure of ``connection``, whatever ended it (a bound of the relay, the
    SDK's own 408, a group, an abandonment, a cut): ``exc`` itself, or a closed ``identity_unverified`` when it would
    pass for an unavailability (:func:`transient`) although the peer ANSWERED something else than the answer expected
    (``_Connection.answered_invalid``). The owner keeps, answers and tries again after nothing else than what this
    function returned (a test reads its source)."""
    if not connection.answered_invalid or not transient(exc):
        return exc
    closed = RelayConnectError("identity_unverified", transient=False)
    closed.__cause__ = exc
    return closed


def transient(exc: BaseException) -> bool:
    """4.5.0 (Lot 2, D4): THE definition of an unavailability that the stdio relay outlives: nobody listens, the
    transport was lost, no answer came within a bound, or the server says that it is starting, overloaded or failing
    (429 and every 5xx, however long it lasts: an error of the server is never a reason to leave its clients without a
    session). Everything else is closed: token, authentication, Host, another store, and any answer that is not the one
    expected (another service on the port)."""
    import httpx
    for leaf in _leaves(exc):
        if isinstance(leaf, RelayConnectError):
            known = leaf.transient
        elif isinstance(leaf, httpx.HTTPStatusError):
            known = leaf.response.status_code == 429 or leaf.response.status_code >= 500
        elif isinstance(leaf, McpError):
            known = leaf.error.code in (types.CONNECTION_CLOSED, 408)
        elif isinstance(leaf, httpx.ProtocolError):
            known = _disconnected(leaf)     # v5: a malformed answer is closed; a connection cut before the answer is not
        else:
            known = isinstance(leaf, (httpx.TransportError, OSError, TimeoutError, anyio.BrokenResourceError,
                                      anyio.ClosedResourceError, anyio.EndOfStream))
        if known:
            return error_code(exc) not in DEFINITIVE_CODES
    return False


# 4.5.0 (Lot 2, v5): the only ``httpx.RemoteProtocolError`` texts that say the peer closed the connection, from httpcore
# 1.0 ("Server disconnected without sending a response.") and h11 0.16 (a body or a connection cut short); every other
# protocol error is an answer that is not HTTP as expected. To review at any upgrade of httpx, httpcore or h11.
DISCONNECTED = ("Server disconnected without sending a response", "peer closed connection without sending complete",
                "peer unexpectedly closed connection")


def _disconnected(exc: BaseException) -> bool:
    """A protocol error that is a cut of the connection, not a malformed answer."""
    import httpx
    return isinstance(exc, httpx.RemoteProtocolError) and str(exc).startswith(DISCONNECTED)


def refused_call(exc: BaseException, name: str, request_id: str) -> str | None:
    """The code of an HTTP refusal (``REFUSED_STATUS``, 412) of THE call ``name`` carrying ``request_id``, or None. One
    tool call sends several requests (preflight, call, catalog, receipt): only the refusal of the call itself, read in
    the request that was refused, proves that it was not executed."""
    import httpx
    for leaf in _leaves(exc):
        if not isinstance(leaf, httpx.HTTPStatusError):
            continue
        code = REFUSED_STATUS.get(leaf.response.status_code,
                                  "identity_changed" if leaf.response.status_code == 412 else None)
        try:
            sent = json.loads(leaf.request.content)
            params = sent["params"]
            if (code and sent["method"] == "tools/call" and params["name"] == name
                    and params["arguments"]["request_id"] == request_id):
                return code
        except (ValueError, KeyError, TypeError, RuntimeError):
            continue
    return None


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
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 412:
        return "identity_changed"       # 4.5.0: Memory-OS-Expected-Store, another store than the verified one
    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in REFUSED_STATUS:
        return REFUSED_STATUS[exc.response.status_code]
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
            status = _answered_status(value.exc)
            if status is not None:
                error["http_status"] = status
            self.last_error = error
            if not value.sent:
                if code == "identity_changed":
                    raise _tagged(IdentityChanged(), error) from value.exc
                text = NOT_SENT_TEXTS.get(code, UNAVAILABLE)
                if code == "upstream_unavailable" and status is not None:
                    text = ANSWERS_ERROR.format(status=status)
                raise _tagged(RuntimeError(f"{code}: {text}"), error) from value.exc
            if code in REFUSED_CODES:  # 4.5.0: final, never replayed here; a mutation: ``DurableRelay`` decides
                raise _tagged(RuntimeError(f"{code}: {REFUSED}"), error) from value.exc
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
                self.use(result.tools)
        except Exception:  # noqa: S110 - the previous catalog stays
            # Preserve a previous valid snapshot if a refresh ever fails. Never
            # catch cancellation or advertise invented upstream capabilities.
            pass

    def use(self, tools) -> None:
        self._tools = [tool.model_copy(deep=True) for tool in tools if tool.name != "memory_request_status"]

    def signature(self) -> str:
        """What a client may see of this snapshot, as one comparable text."""
        return json.dumps([tool.model_dump(mode="json", by_alias=True) for tool in self._tools], sort_keys=True)

    def tools(self, ui: bool = False) -> list[types.Tool]:
        """The catalog as THIS downstream client may see it (4.4.0, A2): ``mcp_app.present_tools`` of the snapshot,
        the very gate of the stdio server; closed by default (no UI tool, no UI ``_meta``)."""
        from ..models import RequestStatusIn
        from ..tool_annotations import TOOL_ANNOTATIONS
        # Always own this descriptor: an upstream outputSchema could reject the
        # relay-local unresolved inventory, which has a different response shape.
        local = types.Tool(name="memory_request_status",
                           description="Local unresolved calls; no automatic replay. Available during upstream outages.",
                           inputSchema=RequestStatusIn.model_json_schema(), icons=branding.tool_icons(),
                           annotations=types.ToolAnnotations(**TOOL_ANNOTATIONS["memory_request_status"]))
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


class LocalInitialize(types.InitializeResult):
    """4.5.0 (Lot 2, D4): the handshake of a relay whose upstream is not there yet (:func:`local_initialize`)."""


def local_initialize() -> LocalInitialize:
    """What THIS installation's server would answer: the relay ships in the same package. ``resources`` and the UI
    extension are declared at once (a client takes them at its handshake only); an upstream that turns out not to offer
    them gives the definitive :data:`RESOURCE_METHOD_ABSENT`. No engine, no store, no model."""
    from .. import __version__
    from ..config import Config
    from ..instructions import build_instructions

    # Written out, not asked of ``memory_os_v4.server``: importing it (and the engine) would cost the client's handshake
    # a tenth of a second for nothing. A test compares the two.
    offered = types.ServerCapabilities(experimental={}, tools=types.ToolsCapability(listChanged=False),
                                       resources=types.ResourcesCapability(subscribe=False, listChanged=False))
    return LocalInitialize(protocolVersion=types.LATEST_PROTOCOL_VERSION, capabilities=mcp_app.with_ui_extension(offered),
                           serverInfo=types.Implementation(name=SERVER_NAME, version=__version__),
                           instructions=build_instructions(Config.from_env()))


def local_catalog() -> list[types.Tool]:
    """The tools of this installation's server, until the upstream's own list is known."""
    from .. import server as local

    return [local._tool(name, model) for name, model in local.TOOL_MODELS.items()]


def initialization_options(server: Server, init: types.InitializeResult) -> InitializationOptions:
    """What the relay declares downstream: the SDK's capabilities of the handlers registered (``resources`` only when
    relayed, ``subscribe``/``listChanged`` False: neither is relayed), plus the UI extension as the upstream declares
    it, if it does. ``experimental`` and other extensions are never copied. 4.5.0 (Lot 2): ``tools.listChanged`` is
    True (:class:`SessionView` sends the notification)."""
    options = server.create_initialization_options(NotificationOptions(tools_changed=True))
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


class SessionView:
    """4.5.0 (Lot 2): what the client of THIS stdio session was told of the upstream, kept in step with the verified
    connections of the owner, which reads the catalog at each of them (``state.catalog``).

    :meth:`follow` sends ``notifications/tools/list_changed`` after a new connection, only when something changed for the
    client: the catalog differs, or the upstream was away since the last time (``state.failures``). A tool call first
    brings the view up to date (:meth:`apply`), and reconnects when the upstream is away (:meth:`reconnect`), so that its
    arguments are prepared (``client_provenance``, the brief's contract) for the upstream that will receive them."""

    def __init__(self, durable: DurableRelay, catalog: SessionToolCatalog, state: UpstreamState) -> None:
        self.durable, self.catalog, self.state = durable, catalog, state
        self.shown: list | None = None  # the upstream's catalog shown, None: the local or the prefetched one
        self.initialized = anyio.Event()
        self.local_due = False          # the local catalog is wanted, and not built yet
        self.told = (-1, "")            # -1: started without an upstream, its arrival is news whatever its catalog

    async def start(self, relay: Relay, *, local: bool) -> None:
        if local or self.state.catalog_owed is not None:
            self.local_due = True       # built after the handshake (``apply``): it imports the server's models
        elif self.state.catalog is None:
            await self.catalog.prefetch(relay)
        self._contract()
        if not local:
            self.apply()
            self.told = self._seen()

    def _contract(self) -> None:
        self.durable.brief_wire_formats, self.durable.brief_budget_supported = self.catalog.brief_contract()
        self.durable.brief_client_supported = self.catalog.brief_client_supported()

    def _seen(self) -> tuple[int, str]:
        return self.state.failures, self.catalog.signature()

    def apply(self) -> None:
        if self.local_due:
            self.local_due = False
            if self.state.catalog is None:
                self.catalog.use(local_catalog())
                self._contract()
        if self.state.catalog is not self.shown:
            self.shown = self.state.catalog
            self.catalog.use(self.shown)
            self._contract()

    def away(self) -> bool:
        """No verified connection is open: the last attempt failed, or the last connection was lost since."""
        return self.state.out or self.state.connections > 0 and not self.state.connected

    async def reconnect(self, relay: Relay) -> None:
        """One bounded sequence, within the bound of a control read: raises the relay's error (nothing was sent)."""
        async def connected(_session) -> None:
            return None
        await relay.control(connected)
        self.apply()

    async def follow(self, write) -> None:
        await self.initialized.wait()               # nothing is sent to a client before its handshake is over
        while True:
            changed = self.state.changed
            self.apply()
            if self.state.connected and self._seen() != self.told:
                self.told = self._seen()
                try:
                    await write.send(SessionMessage(types.JSONRPCMessage(types.JSONRPCNotification(
                        jsonrpc="2.0", method="notifications/tools/list_changed"))))
                except (anyio.BrokenResourceError, anyio.ClosedResourceError):
                    return                          # the client is gone
            await changed.wait()


def unavailable(exc: Exception, *, request_id: str | None = None) -> types.CallToolResult:
    """The answer to a call that found no verified upstream: an error, its code, and that nothing was sent.

    ``request_id`` (4.5.0, v5): a mutation whose request_id an earlier attempt may have executed (the journals say so,
    ``DurableRelay.status_required``): THIS attempt was not sent, the logical operation is unknown: never retryable as
    is, its status must be read first (``logical_status_required``)."""
    code = (getattr(exc, "relay_error", None) or {}).get("code") or "upstream_unavailable"
    if code == "identity_changed":      # what to do is said at every call, not only at the one that saw the change
        text = f"{IdentityChanged()}; nothing was sent"
    else:
        text = str(exc) if "nothing was sent" in str(exc) else f"{code}: {NOT_SENT_TEXTS.get(code, UNAVAILABLE)}"
    earlier = {} if request_id is None else {
        "request_id": request_id, "attempt_outcome": "not_sent", "logical_status_required": True}
    if earlier:
        text += EARLIER_ATTEMPT
    return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text=text)], structuredContent={
        "ok": False, "code": code, "outcome": "not_started", "sent": False,
        "retryable": code in RETRYABLE_CODES and not earlier,
        "message": text, **earlier, **{key: value for key, value in (getattr(exc, "relay_error", None) or {}).items()
                                       if key == "http_status"}})


async def serve(settings: OpsSettings) -> None:
    async with anyio.create_task_group() as tg:
        try:
            async def grace(ready, state) -> None:  # an upstream that accepts and says nothing
                with anyio.move_on_after(START_GRACE_S):
                    await state.attempted.wait()
                if not state.attempted.is_set():
                    state.answered = state.out = True
                    ready(local_initialize())

            async def surviving_owner(settings, requests, ready, *, state) -> None:
                state.resilient = True              # 4.5.0 (Lot 2, D4): P5 repealed for transient failures only
                tg.start_soon(grace, ready, state)
                await owner(settings, requests, ready, state=state)
                state.attempted.set()

            relay, durable, _state, init = await start_upstream(settings, tg, owner_task=surviving_owner)
            if not isinstance(init, BaseException):
                await _serve_stdio(relay, durable, init)  # closes the journal, then the channel, in its ``finally``
        finally:
            # After a failed start (P5) as after the stdio session: only the owner remains, leaving its connection in
            # its own task (the DELETE of the MCP session: httpx bounds each read only, an upstream that drips it would
            # hold it for ever).
            tg.cancel_scope.deadline = min(tg.cancel_scope.deadline, anyio.current_time() + OWNER_CLOSE_S)
    # Fail-closed (P5); outside the task group: a clean exit 1, no traceback. 4.5.0 (v5): also after a local start, at
    # the first closed failure before any verified upstream (``UpstreamState.end``).
    if isinstance(init, BaseException) or _state.ended is not None:
        code = error_code(init if isinstance(init, BaseException) else _state.ended)
        print(f"memory-os relay: cannot reach {settings.url}: {code}", file=sys.stderr)
        if code == "host_rejected":
            print(f"memory-os relay: {HOST_REJECTED_HINT}.", file=sys.stderr)
        raise SystemExit(1)


async def _serve_stdio(relay: Relay, durable: DurableRelay, init: types.InitializeResult) -> None:
    """The stdio server of the relay (``serve``), over a verified upstream or, 4.5.0, while there is none yet
    (:class:`LocalInitialize`)."""
    server = Server(init.serverInfo.name, version=init.serverInfo.version,
                    instructions=init.instructions,
                    website_url=branding.WEBSITE_URL, icons=branding.server_icons())

    catalog = SessionToolCatalog()
    view = SessionView(durable, catalog, relay.state)
    # 4.4.0 (A17): fixed for the session, like the identity (a new upstream capability needs a new client session).
    resources = upstream_offers_resources(init)
    durable.resources = "relayed" if resources else "not_offered_upstream"
    durable.ui_extension = upstream_ui_extension(init) is not None

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        view.apply()
        return catalog.tools(_downstream_ui(server))

    if resources:
        register_resources(server, relay)

    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict):
        view.apply()
        local_status = name == "memory_request_status" and not (arguments or {}).get("request_id")
        if view.away() and not local_status:
            try:
                await view.reconnect(relay)
            except Exception as exc:  # noqa: BLE001 - never a cancellation
                # Otherwise the server is only busy: the call itself waits for it, as before 4.5.0.
                if view.state.out or view.state.locked:
                    if name == "memory_session_brief" and (arguments or {}).get("mode", "compact") == "compact":
                        return durable.brief_refusal(arguments or {}, {"code": unserved(exc) or "upstream_unavailable"})
                    # v5: the journals are read first: an earlier attempt of this request_id may have been executed.
                    request_id = (arguments or {}).get("request_id")
                    earlier = (name in MUTATIONS and isinstance(request_id, str) and bool(request_id)
                               and durable.status_required(request_id))
                    return unavailable(exc, request_id=request_id if earlier else None)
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

    async def initialized(_notification) -> None:
        view.initialized.set()

    server.notification_handlers[types.InitializedNotification] = initialized
    try:
        await view.start(relay, local=isinstance(init, LocalInitialize))
        async with stdio_server() as (r, w), anyio.create_task_group() as group:
            async def ended() -> None:      # 4.5.0 (v5): a closed failure before any verified upstream ends the session
                await relay.state.ending.wait()
                group.cancel_scope.cancel()
            group.start_soon(view.follow, w)
            if relay.state is not None:
                group.start_soon(ended)
            await server.run(r, w, initialization_options(server, init))
            group.cancel_scope.cancel()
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
