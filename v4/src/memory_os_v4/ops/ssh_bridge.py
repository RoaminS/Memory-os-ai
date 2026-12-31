"""``memory-os-admin bridge``: prepare and verify an SSH tunnel to a memory server on another machine (4.4.0, Lot 5;
contract Chantier 4, D13, D14; arbitrages P3, P4, P6, P8, P10, P11). A client-side tool: it manages no daemon.

Topology: ONE store, on ONE machine; the other machine reaches its server through ``ssh``, started by the operator
on the machine that initiates (this one):

- ``--server-on remote``: the server and its store are on DEST; ``ssh -L`` makes the port listen on 127.0.0.1 of THIS
  machine, whose clients (relays) use it;
- ``--server-on local``: the server is on this machine; ``ssh -R`` makes the port listen on 127.0.0.1 of DEST (opened
  by its sshd), whose clients use it.

D13: the server admits only a loopback ``Host`` of ITS OWN port (``http_security``, never relaxed here), so the port
number is the SAME on both ends (``127.0.0.1:P:127.0.0.1:P``); when P is taken where the tunnel would listen, another
number is used on BOTH ends (``--port 8766``) and the server listens on it. P11: on macOS, ``-R`` on 8765 is refused:
it would hand the service on this machine's default port (an operator's production service) to DEST.

``prepare`` prints the exact command of the contract and nothing else: ``-N`` (no remote command), ``-o
ExitOnForwardFailure=yes``, ``-o ServerAliveInterval=15``, ``-o ServerAliveCountMax=3``, one ``-L`` or ``-R`` between
loopback addresses only (no public port), the destination last (a strict form: never an option, a URL or a path).

``verify`` runs on the machine of the clients, in order, and stops at the first failure (fail-closed): the arguments and
``MEMORY_V4_URL`` (host 127.0.0.1: the tunnel listens in IPv4 only); the token FILE (absent or unsafe: refused before
any connection; read ONCE: that one token is sent by every authenticated request of ``verify``, the identity read's
connections and reconnections included (the unauthenticated probe sends none), and the file is never read again during the command); the state of the port; on Linux, the listener read from ``/proc/net/tcp`` and ``tcp6`` (a non-loopback
address or another user's socket is refused before the token is sent; on macOS it is NOT inspected, a limit stated in
the report); ``GET /health`` WITHOUT the token (only the memory server's guard, HTTP 401 Bearer, lets the token go
further; 421 is the Host check of D13); ``GET /health`` WITH the token (each ``GET /health`` ends at ONE deadline,
``PROBE_TOTAL_BOUNDS`` times ``MEMORY_V4_RELAY_CONTROL_TIMEOUT_S``, whatever the pace of the listener; it asks for
``Accept-Encoding: identity`` and reads the body RAW, at most 64 KiB plus one read (128 KiB), never decoded: an answer
that declares another content coding is ``unrecognized``, its body never read); then the identity (``serverInfo`` +
``store_instance_id``) through the relay's own wiring ``relay.start_upstream(..., journal=False)`` (its probe
``relay.probe_store_identity``, its validator ``relay.valid_store_id``, its HTTP client ``auth.http_client``, which
refuses a coded answer at its headers; no ``DurableRelay``, so no journal and no mutation), compared to
``--expect-store-instance-id`` when given. A different server version is a notice. A received value (the version of
``/health``, the server's version, the store id) that holds ``TOKEN_ECHO_RUN`` (24) consecutive characters of the token
in order, case ignored, whatever lies between them (a subsequence), is refused before anything is printed
(``health_unrecognized``, ``identity_unverified``): a whole copy, a truncated, prefixed or upper-cased one, one cut into
pieces or interleaved with any other characters. Not recognized (declared limit, Point B): a copy reordered or encoded
otherwise; a copy spread over several received values, each holding fewer than 24 consecutive characters of the token
in order (each value is checked alone: the token then reads across the printed values, two of them for a token of 43
characters); a copy deprived of one character in every 24 consecutive ones (for a token of 43 characters, all of it
but one or two characters).

What this module NEVER does: start, stop or watch a process (no subprocess, pty or multiprocessing, no exec, spawn or
fork: the operator runs the ssh command); write anything (no file, no journal, no log: while the command runs, no log
record is emitted in the process, ``relay.silenced_logging``); copy from one machine to the other, print or log the
bearer token it reads (``verify`` sends it only in its requests to 127.0.0.1; the operator copies it out of band
into a 0600 file: only its PATH is shown; a listener that holds the token may still send it back in a form not
recognized, declared limit above, and the report then prints what it received); echo a
received value in a message, or the text of an exception (fixed English messages; a foreign exception is reduced to
``diagnostics.exception_label``; a report prints, as received, only the store id of the identity and the versions
reduced by ``shown``, never one that holds, alone, 24 consecutive characters of the token in order). The one file it
opens itself is read-only: ``/proc/net/tcp`` and ``/proc/net/tcp6`` (Linux). The six relay timing variables are
validated as the relay does (``relay_settings_invalid``, the names only) before anything is contacted.

D14: macOS and Linux only; refused natively on Windows, before any setting, file or socket is read.

Named ``ssh_bridge``: ``mcp_app.BRIDGE_*`` already names the dashboard's postMessage bridge and ``bridges/`` holds the
v4 client template (``bridges/shared-v4``).
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shlex
import sys
from urllib.parse import urlsplit

from .. import _winfs
from .auth import IDENTITY_CODING, SERVER_NAME, content_coded
# After the identity read: the owner leaves its connection within the relay's own bound (one constant); and the
# command's logging silence (``main``).
from .relay import OWNER_CLOSE_S, silenced_logging

LOOPBACK = "127.0.0.1"
SSH_OPTIONS = ("-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3")
FORWARD_FLAGS = {"remote": "-L", "local": "-R"}
# user@host or host: ASCII letters, digits, dot, underscore, hyphen; never a leading hyphen (no "-oProxyCommand=..."),
# no ":", "/", "[", space, control or non-ASCII character (no URL, no IPv6 literal, no port, no path).
DESTINATION = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9._-]{0,63}@)?[A-Za-z0-9][A-Za-z0-9._-]{0,252}", re.ASCII)
MIN_PORT, MAX_PORT = 1024, 65535
DEFAULT_PORT = 8765        # the default port of a memory server (settings): the production service of an operator
ALTERNATE_PORT = 8766      # D13: the documented other number, on BOTH ends
BODY_LIMIT = 64 * 1024
# A whole ``GET /health`` ends at ONE deadline of this many bounds: httpx bounds each operation only, so a listener that
# drips its status line, its headers or its body byte by byte, each gap below the bound, could hold a probe for hours.
# The deadline (``anyio.fail_after``) cancels the connection, the request, the head and the body alike.
PROBE_TOTAL_BOUNDS = 3
# r1-borne-get-3 (cr2-complement, cr3): a received value about to be printed may not hold this many consecutive
# characters of the token IN ORDER, case ignored, whatever lies between them (``_carries``): a literal test let a copy
# cut by one character through, a run of 16 a copy with a character inserted every 15. 24, measured (cr3, 275 000
# seeded draws, tokens of 43 and 256 characters): never reached by chance by a uuid4 (at most 10), a ``shown`` value of
# 64 characters (11) or a store id of 200 random characters (22, of the token's own alphabet).
TOKEN_ECHO_RUN = 24
PROC_NET = "/proc/net/"
PROC_LIMIT = 8 * 1024 * 1024
TCP_LISTEN = "0A"
TOKEN_CHECKS = "regular, this user, 0600, one link"  # noqa: S105 - a description, not a credential
_HEX = re.compile(r"[0-9A-Fa-f]+", re.ASCII)
_UID = re.compile(r"[0-9]{1,10}", re.ASCII)
_SHOWN = re.compile(r"[0-9A-Za-z.+-]{1,64}", re.ASCII)

# Every code of a bridge report (the anti-drift list of the documentation). Exit codes: 0 success, 2 usage, platform,
# settings or arguments, 1 any other refusal.
PREPARE_CODES = frozenset({"bridge_prepared", "invalid_destination", "invalid_port", "reverse_default_port_refused",
                           "local_port_in_use", "port_state_unknown", "local_server_absent",
                           "local_server_unrecognized"})
# The relay's codes a failed identity read is reported with (``relay.error_code``); any other: upstream_unavailable.
RELAY_CODES = frozenset({"token_missing", "token_invalid", "authentication_rejected", "host_rejected",
                         "connect_timeout", "identity_unverified", "control_timeout", "call_timeout",
                         "upstream_unavailable"})
VERIFY_CODES = frozenset({"bridge_verified", "url_host_unsupported", "invalid_expected_identity", "token_missing",
                          "token_invalid", "tunnel_down", "port_state_unknown", "listener_public",
                          "listener_foreign_owner", "listener_unknown", "host_rejected", "tunnel_no_upstream",
                          "tunnel_timeout", "foreign_service", "authentication_rejected", "health_unrecognized",
                          "upstream_not_memory_os", "store_identity_mismatch"}) | RELAY_CODES
COMMON_CODES = frozenset({"bridge_unsupported_platform", "settings_invalid", "relay_settings_invalid",
                          "bridge_failed"})
CODES = PREPARE_CODES | VERIFY_CODES | COMMON_CODES
NOTICES = frozenset({"url_not_set", "url_differs", "listener_not_inspected", "engine_cold", "identity_not_pinned",
                     "version_differs"})

HOST_HINT = ("use the SAME port number on both ends of the tunnel (8766 on both ends if 8765 is taken: "
             "memory-os-admin bridge prepare --port 8766, the server listening on 127.0.0.1:8766); the server's Host "
             "check is never relaxed")
NOT_SENT = "the token was not sent."


class BridgeRefused(Exception):
    """A refusal of the bridge: a stable ``code``, a fixed English ``message`` (never a received value), the exit code
    ``rc`` (2: usage, platform, settings, arguments; 1: the tunnel or the server), the ``step`` and fixed details."""

    def __init__(self, code: str, message: str, *, step: str, rc: int = 1, **details) -> None:
        super().__init__(code)
        self.code, self.message, self.step, self.rc, self.details = code, message, step, rc, details

    def result(self) -> tuple[int, dict]:
        return self.rc, {"ok": False, "code": self.code, "step": self.step, "error": self.message, **self.details}


def _notice(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def shown(value) -> str:
    """A version (or a name) as printed: only a short plain value; any other text of the peer is never echoed."""
    return value if isinstance(value, str) and _SHOWN.fullmatch(value) else "unknown"


def _carries(token: str, value) -> bool:
    """r1-borne-get-3: ``value``, received and about to be printed (a version, the store id), holds the token or a part
    of it (a listener that received it may send it back): ``TOKEN_ECHO_RUN`` consecutive characters of the token, case
    ignored (``str.casefold`` of both), found IN ORDER in ``value`` whatever lies between them (a subsequence, cr3): a
    whole copy, a truncated, prefixed or upper-cased one, one cut into pieces or interleaved with any other characters
    (a dot, a space, a hyphen, a letter of the token's own alphabet, every other character). ``verify`` then refuses
    with a fixed message. Not recognized (declared limit, ``SSH_BRIDGE_v1.md``, Point B): a copy reordered or encoded
    otherwise (another alphabet, a transposition); a copy spread over several values (each value is checked alone);
    a copy deprived of one character in every ``TOKEN_ECHO_RUN`` consecutive ones (for a token of 43 characters, all
    of it but one or two characters)."""
    if not isinstance(value, str):
        return False
    secret, received = token.casefold(), value.casefold()
    run = min(TOKEN_ECHO_RUN, len(secret))
    return any(_in_order(secret[start:start + run], received) for start in range(len(secret) - run + 1))


def _in_order(window: str, received: str) -> bool:
    """``window`` is a subsequence of ``received``: its characters in order, anything between them."""
    rest = iter(received)
    return all(character in rest for character in window)


# --------------------------------------------------------------------------------------------- the ssh command
def valid_destination(value) -> bool:
    return isinstance(value, str) and DESTINATION.fullmatch(value) is not None


def check_destination(value) -> str:
    if not valid_destination(value):
        raise BridgeRefused("invalid_destination", "DEST must be host or user@host (letters, digits, '.', '_', '-'; "
                            "not starting with '-'; no port, URL, path or IPv6 literal): prefer an alias of your ssh "
                            "configuration (this tool never reads it).", step="arguments", rc=2)
    return value


def check_port(value) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not MIN_PORT <= value <= MAX_PORT:
        raise BridgeRefused("invalid_port", "the port must be a number from 1024 to 65535, the same on both ends of "
                            "the tunnel.", step="arguments", rc=2)
    return value


def forward_spec(port: int) -> str:
    """D13: the same port number on both ends, loopback addresses on both ends (no public port)."""
    port = check_port(port)
    return f"{LOOPBACK}:{port}:{LOOPBACK}:{port}"


def ssh_argv(server_on: str, port: int, destination: str) -> list[str]:
    """Pure: THE command of the contract, no other option; ``-N``: no remote command; no token by construction."""
    if server_on not in FORWARD_FLAGS:
        raise BridgeRefused("bridge_failed", "internal: --server-on is remote or local.", step="arguments", rc=2)
    return ["ssh", *SSH_OPTIONS, FORWARD_FLAGS[server_on], forward_spec(port), check_destination(destination)]


def client_url(port: int) -> str:
    return f"http://{LOOPBACK}:{port}/mcp/"


# -------------------------------------------------------------------------------------------- HTTP probes
async def _get_within(port: int, timeout: float, token: str | None, read_body: bool, *, host: str = LOOPBACK,
                      peer: list | None = None) -> tuple:
    """The one ``GET /health`` of :func:`_get`, under ONE deadline (``anyio.fail_after``, ``PROBE_TOTAL_BOUNDS`` times
    ``timeout``) that covers the connection, the request, the status line and headers and the body: whatever the pace
    of the listener, it ends ``timeout`` at that deadline. Each operation keeps its own bound ``timeout`` (httpx).

    The body is read RAW (``aiter_raw``: never decoded, whatever the listener declares), at most ``BODY_LIMIT`` plus
    one read, and never when the answer declares a content coding other than ``identity`` (``auth.content_coded``):
    httpx would decode it synchronously and without a cap, out of the deadline's reach (a ``deflate, deflate`` of a
    few hundred bytes is gigabytes); the body is then None (not read), so ``probe_health`` says ``unrecognized``. The
    request asks for ``Accept-Encoding: identity`` (the memory server never compresses). ``host``: 127.0.0.1 for the
    bridge, always; the relay gives the loopback host of its own URL (``[::1]`` in brackets), and ``peer`` (4.5.0, Lot 2,
    v6): a list that receives the IP address that answered, an answer that is not HTTP being then ``other`` and no
    longer ``closed``."""
    import anyio
    import httpx

    headers = {"Accept": "application/json", "Accept-Encoding": IDENTITY_CODING}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    try:
        with anyio.fail_after(PROBE_TOTAL_BOUNDS * timeout):
            async with httpx.AsyncClient(trust_env=False, follow_redirects=False,
                                         timeout=httpx.Timeout(timeout)) as client:
                async with client.stream("GET", f"http://{host}:{port}/health", headers=headers) as response:
                    if peer is not None:
                        peer.append(response.extensions["network_stream"].get_extra_info("server_addr")[0])
                    body = None
                    if read_body and not content_coded(response.headers):
                        raw = bytearray()
                        async for chunk in response.aiter_raw():
                            raw += chunk
                            if len(raw) > BODY_LIMIT:
                                break
                        body = bytes(raw)
                    return ("answered", response.status_code, tuple(response.headers.get_list("www-authenticate")),
                            body)
    except (TimeoutError, httpx.TimeoutException):     # the whole deadline, or the bound of one operation
        return ("timeout", None, (), None)
    except httpx.ConnectError:
        return ("refused", None, (), None)
    except (httpx.NetworkError, httpx.RemoteProtocolError) as exc:
        if peer is not None:
            from .relay import transient
            return ("closed" if transient(exc) else "other", None, (), None)
        return ("closed", None, (), None)
    except httpx.HTTPError:
        return ("other", None, (), None)


def _get(port: int, timeout: float, token: str | None, *, read_body: bool = True) -> tuple:
    """One ``GET /health`` on 127.0.0.1:port (httpx, no proxy from the environment, no redirect, ``Accept-Encoding:
    identity``): ``("answered", status, www-authenticate values, body)`` or ``(outcome, None, (), None)`` with outcome
    ``timeout``, ``refused`` (nothing accepted the connection), ``closed`` (accepted, then closed without an answer) or
    ``other``. ``body``: the RAW bytes of the body (never decoded), read up to 64 KiB plus one read of at most 64 KiB;
    None when it is not read: without ``read_body``, or when the answer declares a content coding other than
    ``identity`` (its body is never read nor decoded). Each operation is bounded by ``timeout`` and the whole GET
    (connection, request, status line and headers, body) by ONE deadline, ``PROBE_TOTAL_BOUNDS`` times it: a listener
    that drips its head or its body byte by byte never holds the command, and nothing it sends is decoded. Runs its own
    event loop (``anyio.run``, as the identity read does): called from synchronous code only (``prepare``,
    ``verify``)."""
    import anyio

    return anyio.run(_get_within, port, timeout, token, read_body)


def probe_unauthenticated(port: int, timeout: float) -> str:
    """``GET /health`` WITHOUT the token: ``guard`` (HTTP 401 with ``WWW-Authenticate: Bearer``: the guard of a memory
    server that accepts the Host ``127.0.0.1:port``), ``host_refused`` (HTTP 421: a Host check of another port, D13),
    ``closed``, ``timeout``, ``refused`` or ``other`` (any other answer, a 200 without token included). The status and
    the headers decide: the body is never read."""
    outcome, status, authenticate, _body = _get(port, timeout, None, read_body=False)
    if outcome != "answered":
        return outcome
    if status == 401 and any(value.strip().lower().startswith("bearer") for value in authenticate):
        return "guard"
    return "host_refused" if status == 421 else "other"


def probe_health(port: int, token: str, timeout: float) -> dict:
    """``GET /health`` WITH the token: ``{"outcome": "ok", "version", "engine_loaded"}`` for a JSON object with ``ok``
    true, ``server`` memory-os-v4 and ``transport`` http; otherwise ``rejected`` (401), ``host_refused`` (421),
    ``unrecognized`` (a coded answer included: its body is not read), or the outcome of the connection."""
    outcome, status, _authenticate, body = _get(port, timeout, token)
    if outcome != "answered":
        return {"outcome": outcome}
    if status in (401, 403):
        return {"outcome": "rejected"}
    if status == 421:
        return {"outcome": "host_refused"}
    data = None
    if status == 200 and body is not None and len(body) <= BODY_LIMIT:
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            data = None
    if not (isinstance(data, dict) and data.get("ok") is True and data.get("server") == SERVER_NAME
            and data.get("transport") == "http"):
        return {"outcome": "unrecognized"}
    loaded = data.get("engine_loaded")
    return {"outcome": "ok", "version": shown(data.get("version")),
            "engine_loaded": loaded if isinstance(loaded, bool) else None}


# ---------------------------------------------------------------------------------------- listeners (Linux)
def parse_proc_net(text: str, port: int, *, v6: bool, byteorder: str | None = None) -> list | None:
    """Pure: the LISTENING sockets (state 0A) of ``port`` in a ``/proc/net/tcp`` (``v6``: ``tcp6``) text, each
    ``{"address", "loopback", "uid"}``; None when the text is not that table (a missing header, a malformed line).
    The kernel prints each 32-bit word of the address in host order (``byteorder``, default this machine's)."""
    byteorder = sys.byteorder if byteorder is None else byteorder
    lines = text.splitlines()
    if not lines or lines[0].split()[:2] != ["sl", "local_address"]:
        return None
    width = 32 if v6 else 8
    found = []
    for line in lines[1:]:
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) < 10:
            return None
        address, _, port_hex = fields[1].partition(":")
        state, uid = fields[3], fields[7]
        if (len(address) != width or len(port_hex) != 4 or not _HEX.fullmatch(address + port_hex)
                or len(state) != 2 or not _HEX.fullmatch(state) or not _UID.fullmatch(uid)):
            return None
        if state.upper() != TCP_LISTEN or int(port_hex, 16) != port:
            continue
        raw = b"".join(int(address[i:i + 8], 16).to_bytes(4, byteorder) for i in range(0, width, 8))
        ip = ipaddress.ip_address(raw)
        effective = getattr(ip, "ipv4_mapped", None) or ip
        found.append({"address": str(ip), "loopback": effective.is_loopback, "uid": int(uid)})
    return found


def _read_proc_net(name: str) -> str | None:
    """``/proc/net/<name>`` (``tcp`` or ``tcp6``), opened READ-ONLY; None when it does not exist."""
    if name not in ("tcp", "tcp6"):
        raise ValueError("tcp or tcp6")
    try:
        with open(PROC_NET + name, encoding="ascii") as stream:
            text = stream.read(PROC_LIMIT + 1)
    except FileNotFoundError:
        return None
    if len(text) > PROC_LIMIT:
        raise ValueError("table too large")
    return text


def inspect_listeners(port: int, *, platform: str | None = None, read=None, uid: int | None = None) -> dict:
    """Linux: who listens on 127.0.0.1:port, read from ``/proc/net/tcp`` and ``tcp6`` (``tcp6`` absent is tolerated).
    ``verdict``: ``ok`` (every listener on a loopback address and owned by this user), ``public`` (a listener on a
    non-loopback address: ``0.0.0.0``, ``::``, e.g. sshd with ``GatewayPorts yes``), ``foreign_owner`` (another user's
    socket) or ``unknown`` (unreadable, malformed, or no listener found). Other systems: not inspected (macOS: no
    unprivileged reading of socket owners here; a limit stated in the report)."""
    platform = sys.platform if platform is None else platform
    if not platform.startswith("linux"):
        return {"inspected": False, "verdict": "not_inspected", "platform": shown(platform),
                "limit": "the owner and the address of the listener are not inspected on this system: a listener of "
                         "another user on 127.0.0.1 cannot be told apart here"}
    read = _read_proc_net if read is None else read
    try:
        own = os.getuid() if uid is None else uid
        listeners = parse_proc_net(read("tcp") or "", port, v6=False)
        text6 = read("tcp6")
        more = [] if text6 is None else parse_proc_net(text6, port, v6=True)
    except Exception:  # noqa: BLE001 - unreadable: never evidence of a safe listener
        listeners = more = None
    if listeners is None or more is None or not listeners + more:
        return {"inspected": True, "verdict": "unknown", "listeners": []}
    every = listeners + more
    if any(not item["loopback"] for item in every):
        verdict = "public"
    elif any(item["uid"] != own for item in every):
        verdict = "foreign_owner"
    else:
        verdict = "ok"
    return {"inspected": True, "verdict": verdict,
            "listeners": [{**item, "own": item["uid"] == own} for item in every]}


# ----------------------------------------------------------------------------------------------- identity
async def read_identity(settings, *, token: str | None = None, start=None) -> tuple:
    """The server's identity through THE wiring of the relay (P6): ``relay.start_upstream(settings, group,
    journal=False, pinned_token=token)``: its bounded sequence, its ``serverInfo`` and its probe ``memory_request_status
    {}`` (contract l3-v2), no ``DurableRelay`` (no journal, no mutation). ``("ok", UpstreamIdentity)`` or ``("failed",
    code)``. ``token`` (given by ``verify``): the token it read ONCE, sent at every connection and reconnection of this read;
    when ``token`` is given, the token file is not read again (a rotation during ``verify`` is not seen: the next
    ``verify`` sees it); without it, the default wiring of the relay reads the file at each connection. An empty
    ``token`` is refused before any connection (``token_missing: nothing sent``)."""
    import anyio

    from . import relay

    start = relay.start_upstream if start is None else start
    async with anyio.create_task_group() as group:
        upstream, durable, state, init = await start(settings, group, journal=False, pinned_token=token)
        try:
            if isinstance(init, BaseException):
                return ("failed", relay.error_code(init))
            return ("ok", state.identity)
        finally:
            if durable is not None:          # never with journal=False; closed all the same
                durable.close()
            if upstream is not None:
                await upstream.aclose()      # the owner leaves its connection in its own task
            group.cancel_scope.deadline = min(group.cancel_scope.deadline, anyio.current_time() + OWNER_CLOSE_S)


def _identity(settings, token: str) -> tuple:
    """:func:`read_identity` with the token of ``verify`` (held by a closure: no object whose text shows it)."""
    import anyio

    async def pinned() -> tuple:
        return await read_identity(settings, token=token)

    return anyio.run(pinned)


# ------------------------------------------------------------------------------------------------- prepare
def prepare(settings, *, server_on: str, destination: str, port: int | None = None, environ=None,
            platform: str | None = None, port_state=None, probe=None, timeout: float | None = None) -> tuple:
    """``bridge prepare``: the exact ssh command and the steps; no token read, nothing written, nothing started.
    Injection points (tests): ``port_state``, ``probe``, ``timeout``, ``platform``, ``environ``."""
    from . import relay

    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    check_destination(destination)
    chosen = check_port(settings.port if port is None else port)
    if server_on == "local" and chosen == DEFAULT_PORT and platform == "darwin":
        raise BridgeRefused("reverse_default_port_refused", "ssh -R on port 8765 from macOS is refused: it would hand "
                            "the service on this machine's default port (a production service) to DEST. Run the "
                            "server to share on another port, on BOTH ends: --port 8766 and the server listening on "
                            "127.0.0.1:8766.", step="arguments", rc=2, port=chosen)
    argv = ssh_argv(server_on, chosen, destination)
    if port_state is None:
        from .service import port_state
    probe = probe_unauthenticated if probe is None else probe
    timeout = relay.CONTROL_TIMEOUT_S if timeout is None else timeout
    other = ALTERNATE_PORT if chosen == DEFAULT_PORT else None
    hint_port = f"--port {other}" if other else "--port N (another free number)"
    state = port_state(chosen)
    if server_on == "remote":
        if state == "listening":
            answer = probe(chosen, timeout)
            holder = {"guard": "memory_os", "host_refused": "foreign", "other": "foreign"}.get(answer, "unknown")
            raise BridgeRefused(
                "local_port_in_use", "this port is already taken on this machine: ssh -L could not listen on it "
                "(ExitOnForwardFailure would stop ssh) and the clients would reach that service instead. If it is this "
                "tunnel, already running, run memory-os-admin bridge verify instead.", step="port", port=chosen,
                holder=holder, hint=f"use another port on BOTH ends: {hint_port} here, and the server on DEST "
                                    "listening on 127.0.0.1 with that same number")
        if state != "free":
            raise BridgeRefused("port_state_unknown", "the state of this port could not be read (only a refused "
                                "connection proves it free).", step="port", port=chosen)
    else:
        if state == "free":
            raise BridgeRefused("local_server_absent", "no memory server listens on 127.0.0.1 with this port on this "
                                "machine: start it there first (the same port number on both ends).", step="port",
                                port=chosen)
        if state != "listening":
            raise BridgeRefused("port_state_unknown", "the state of this port could not be read (only a refused "
                                "connection proves it free).", step="port", port=chosen)
        if probe(chosen, timeout) != "guard":
            raise BridgeRefused("local_server_unrecognized", "the service on this port is not recognized as a memory "
                                "server (its unauthenticated /health is not the guard's HTTP 401 Bearer); nothing is "
                                "prepared.", step="probe", port=chosen)
    forward = server_on == "remote"
    here, there = "this machine", destination
    command = shlex.join(argv)
    url = client_url(chosen)
    client = here if forward else there
    steps = [
        f"Copy the token file of the server ({there if forward else here}) to {client} out of band, mode 0600; if "
        f"{client} runs its own memory server, into a file of its own (never over that server's token); do it before "
        "any setup or token create there. prepare never reads the token; verify reads it from MEMORY_V4_TOKEN_FILE and "
        "sends it only to 127.0.0.1 on the port of MEMORY_V4_URL, once that port answered the unauthenticated probe "
        "as the guard does (whatever listens there; on macOS the listener is not inspected); it never prints it, "
        "except as received from a listener that sends it back in a form not recognized (SSH_BRIDGE_v1.md, "
        "section 2).",
        (f"On {there}, the memory server listens on 127.0.0.1:{chosen}: the same port number on both ends (the "
         "server's Host check is never relaxed)." if forward else
         f"The memory server of this machine listens on 127.0.0.1:{chosen} (checked). On {there}, sshd must allow TCP "
         "forwarding (AllowTcpForwarding) and keep GatewayPorts no (the default), so that the forwarded port listens "
         "on 127.0.0.1 only, and set ClientAliveInterval 15 and ClientAliveCountMax 3 (required with ssh -R: sshd "
         "frees the port only when it drops the session; a stale session keeps it, accepting and never answering, "
         "and makes the next ssh exit, ExitOnForwardFailure)."),
        f"In a terminal of this machine, start the tunnel: {command} (this tool starts nothing; ExitOnForwardFailure "
        "stops ssh if the port cannot be forwarded; ServerAliveInterval and ServerAliveCountMax end it about 45 s "
        "after the link is lost).",
        f"On {client}, set MEMORY_V4_URL={url} and MEMORY_V4_TOKEN_FILE to the copied file, then run "
        "memory-os-admin bridge verify, then memory-os-admin snippet <client> or memory-os-admin setup; never "
        f"quickstart on {client} (it would install a second server and a second store).",
    ]
    notices = []
    if "MEMORY_V4_URL" not in environ:
        notices.append(_notice("url_not_set", "MEMORY_V4_URL is not set in this shell: its default port was used; set "
                                              "MEMORY_V4_URL (for example http://127.0.0.1:8766/mcp/) BEFORE prepare."))
    elif settings.port != chosen:
        notices.append(_notice("url_differs", f"MEMORY_V4_URL of this shell uses another port: the clients of this "
                                              f"tunnel need MEMORY_V4_URL={url} (the same port on both ends)."))
    return 0, {
        "ok": True, "code": "bridge_prepared", "server_on": server_on, "direction": "forward" if forward else "reverse",
        "ssh_destination": destination, "port": chosen, "ssh_argv": argv, "ssh_command": command,
        "tunnel_listens_on": {"machine": here if forward else there, "address": f"{LOOPBACK}:{chosen}"},
        "server_listens_on": {"machine": there if forward else here, "address": f"{LOOPBACK}:{chosen}"},
        "client_machine": client, "client_env": {"MEMORY_V4_URL": url}, "port_state": state, "steps": steps,
        "notices": notices,
    }


# -------------------------------------------------------------------------------------------------- verify
_PROBE_REFUSALS = {
    "refused": ("tunnel_down", "nothing accepts connections on this port: the tunnel is not running (the port is "
                               "free, ssh can listen on it)."),
    "host_refused": ("host_rejected", "the server refused the Host of this port (HTTP 421): the two ends of the tunnel "
                                      "use different port numbers."),
    "closed": ("tunnel_no_upstream", "the port accepted the connection and closed it without an answer: the tunnel is "
                                     "up, but no server answers at its other end."),
    "timeout": ("tunnel_timeout", "the port accepted the connection but no whole answer came within the bounds of "
                                  "the probe (MEMORY_V4_RELAY_CONTROL_TIMEOUT_S for each operation, three times it "
                                  "for the whole request)."),
    "other": ("foreign_service", "this port is held by another service (its unauthenticated /health is not the memory "
                                 "server's guard): the tunnel cannot listen there and the clients would reach that "
                                 "service."),
}
_LISTENER_REFUSALS = {
    "public": ("listener_public", "the listener of this port accepts non-loopback addresses (for example sshd with "
                                  "GatewayPorts yes): anyone who reaches this machine could reach the server."),
    "foreign_owner": ("listener_foreign_owner", "the listener of this port belongs to another user of this machine: "
                                                "it would receive the token of every client."),
    "unknown": ("listener_unknown", "the listener of this port could not be read in /proc/net/tcp (unreadable, "
                                    "malformed, or not found)."),
}


def verify(settings, *, expected: str | None = None, platform: str | None = None, fragment_keys=(), port_state=None,
           listeners=None, probe=None, health=None, identity=None, token_reader=None,
           timeout: float | None = None) -> tuple:
    """``bridge verify``, in order, fail-closed (see the module docstring). Injection points (tests), real by default:
    ``port_state``, ``listeners`` (port -> the result of :func:`inspect_listeners`), ``probe``, ``health``,
    ``identity`` (settings -> ``("ok", UpstreamIdentity)`` | ``("failed", code)``), ``token_reader``, ``timeout``."""
    from .. import __version__
    from . import relay
    from .auth import SecretFileError, read_token

    if expected is not None and not relay.valid_store_id(expected):
        raise BridgeRefused("invalid_expected_identity", "--expect-store-instance-id takes the opaque store_instance_id "
                            "a verify printed (1 to 200 characters, no control, line or paragraph separator "
                            "character).",
                            step="arguments", rc=2)
    port = settings.port
    if urlsplit(settings.url).hostname != LOOPBACK:
        raise BridgeRefused("url_host_unsupported", "MEMORY_V4_URL must use the host 127.0.0.1 for a tunnel (ssh "
                            "listens in IPv4 only): http://127.0.0.1:<port>/mcp/.", step="settings", rc=2, port=port)
    timeout = relay.CONTROL_TIMEOUT_S if timeout is None else timeout
    token_file = {"path": str(settings.token_file), "checked": TOKEN_CHECKS}
    # b. the token FILE, before any connection: never printed, never logged. Read ONCE: this one token is sent by every
    # authenticated request of verify (``/health``, the identity read and its reconnections; the unauthenticated probe
    # sends none); the file is never read again here.
    try:
        token = (read_token if token_reader is None else token_reader)(settings.token_file)
    except SecretFileError:
        raise BridgeRefused("token_invalid", "the token file is unsafe or malformed: it must be a regular file of this "
                            "user, mode 0600, one link, holding the server's token (nothing was contacted).",
                            step="token", token_file={"path": token_file["path"]}) from None
    if token is None:
        raise BridgeRefused("token_missing", "no token file at MEMORY_V4_TOKEN_FILE: copy the server's token out of "
                            "band, mode 0600; this tool never copies it from one machine to the other (nothing was contacted).",
                            step="token",
                            token_file={"path": token_file["path"]})
    # c. the port.
    if port_state is None:
        from .service import port_state
    state = port_state(port)
    if state == "free":
        raise BridgeRefused("tunnel_down", _PROBE_REFUSALS["refused"][1], step="port", port=port,
                            port_state=state, hint=NOT_SENT)
    if state != "listening":
        raise BridgeRefused("port_state_unknown", "the state of this port could not be read (only a refused "
                            "connection proves it free); " + NOT_SENT, step="port", port=port, port_state=state)
    # d. the listener (Linux): refused before the token is sent.
    seen = (inspect_listeners(port, platform=platform) if listeners is None else listeners(port))
    notices = []
    if seen.get("inspected"):
        if seen.get("verdict") != "ok":
            verdict = seen.get("verdict") if seen.get("verdict") in _LISTENER_REFUSALS else "unknown"
            code, message = _LISTENER_REFUSALS[verdict]
            raise BridgeRefused(code, f"{message} {NOT_SENT}", step="listener", port=port,
                                listener={"inspected": True, "verdict": verdict,
                                          "listeners": list(seen.get("listeners") or [])})
    else:
        notices.append(_notice("listener_not_inspected", "the listener of this port was not inspected on this system "
                                                         "(macOS): its owner is not checked (declared limit)."))
    # e. the unauthenticated probe: only the memory server's guard lets the token go further.
    answer = probe(port, timeout) if probe is not None else probe_unauthenticated(port, timeout)
    if answer != "guard":
        code, message = _PROBE_REFUSALS.get(answer, _PROBE_REFUSALS["other"])
        details = {"hint": HOST_HINT} if code == "host_rejected" else {}
        raise BridgeRefused(code, f"{message} {NOT_SENT}", step="probe", port=port, **details)
    # f. /health with the token.
    found = health(port, token, timeout) if health is not None else probe_health(port, token, timeout)
    outcome = found.get("outcome")
    if outcome == "rejected":
        raise BridgeRefused("authentication_rejected", "the server refused the token of MEMORY_V4_TOKEN_FILE: copy the "
                            "server's token file again (out of band, mode 0600).", step="health", port=port)
    if outcome in _PROBE_REFUSALS and outcome != "other":
        code, message = _PROBE_REFUSALS[outcome]
        raise BridgeRefused(code, message, step="health", port=port,
                            **({"hint": HOST_HINT} if code == "host_rejected" else {}))
    if outcome != "ok":
        raise BridgeRefused("health_unrecognized", "the authenticated /health is not the memory server's answer "
                            "(ok, server memory-os-v4, transport http).", step="health", port=port)
    if _carries(token, found.get("version")):       # r1-borne-get-3: never printed back, nor anything after it
        raise BridgeRefused("health_unrecognized", "the authenticated /health is not the memory server's answer: it "
                            "carries the token back (the value is never printed).", step="health", port=port)
    if found.get("engine_loaded") is False:
        notices.append(_notice("engine_cold", "the server's engine is not loaded yet: the identity read may take "
                                              "longer (start the server with --warm)."))
    # g. the identity, through the relay's own wiring, without any journal, with THE token read at b: every connection
    # and reconnection of the identity read sends it, the token file is not read again (``_carries`` below filters
    # against the one token that was sent).
    kind, value = _identity(settings, token) if identity is None else identity(settings)
    if kind != "ok":
        # 4.5.0 (Lot 2): a server whose store is not open yet has not attested it; same code, with the hint below.
        code = ("identity_unverified" if value == "upstream_not_ready" or value in relay.STORE_FAILURES
                else value if value in RELAY_CODES else "upstream_unavailable")
        details = {"hint": HOST_HINT} if code == "host_rejected" else {}
        if found.get("engine_loaded") is False and code in ("identity_unverified", "control_timeout",
                                                            "connect_timeout"):
            details["hint"] = ("the server is still starting: verify again in a few seconds"
                               if value == "upstream_not_ready" else "the engine was cold: start the server with --warm, or raise "
                               "MEMORY_V4_RELAY_CONTROL_TIMEOUT_S, then verify again")
        if value in relay.STORE_FAILURES:       # 4.5.0 (Lot 5): verifying again changes nothing
            details["hint"] = relay.store_remedy(value)
        raise BridgeRefused(code, "the identity of the server (serverInfo and store_instance_id) could not be verified "
                            "through the tunnel; nothing was written and no mutation was sent.", step="identity",
                            port=port, **details)
    if value is None or value.server_name != SERVER_NAME:
        raise BridgeRefused("upstream_not_memory_os", "the MCP service behind this port is not memory-os-v4; nothing "
                            "was written and no mutation was sent.", step="identity", port=port)
    store = value.store_instance_id
    if not relay.valid_store_id(store):
        raise BridgeRefused("identity_unverified", "the server did not attest a store_instance_id.", step="identity",
                            port=port)
    # r1-borne-get-3: a received value that holds a run of the token (``_carries``) is refused BEFORE the comparison and
    # the next steps (the report, the pinned command of ``next``: an argv): a fixed message, the value never printed.
    if _carries(token, store) or _carries(token, shown(value.server_version)):
        raise BridgeRefused("identity_unverified", "the identity the server attested carries the token back (the "
                            "value is never printed): do not connect clients through it.", step="identity", port=port)
    if expected is not None and store != expected:
        raise BridgeRefused("store_identity_mismatch", "the store behind this tunnel is not the expected one "
                            "(--expect-store-instance-id): another store, another server or another tunnel target; "
                            "do not connect clients through it.", step="identity", port=port,
                            identity={"store_instance_id": store, "expected": expected})
    if expected is None:
        notices.append(_notice("identity_not_pinned", "no --expect-store-instance-id: run verify on the machine of the "
                                                      "store, then here with --expect-store-instance-id."))
    if value.server_version != __version__:
        notices.append(_notice("version_differs", "the server and this command are different versions (a notice: "
                                                  "the relay speaks to every server of contract l3-v2)."))
    nexts = [f"memory-os-admin snippet {key}" for key in fragment_keys]
    nexts.append("memory-os-admin setup")
    if expected is None:
        nexts.append(f"memory-os-admin bridge verify --expect-store-instance-id {shlex.quote(store)}")
    return 0, {
        "ok": True, "code": "bridge_verified", "url": settings.url, "port": port, "token_file": token_file,
        "port_state": state, "listener": seen, "guard": {"unauthenticated": 401, "host_accepted": True},
        "health": {"server": SERVER_NAME, "version": found.get("version"),
                   "engine_loaded": found.get("engine_loaded")},
        "identity": {"server_name": SERVER_NAME, "server_version": shown(value.server_version), "contract": "l3-v2",
                     "store_instance_id": store, "pinned": expected is not None},
        "local_version": __version__, "control_timeout_s": timeout, "notices": notices,
        "relay_env": {"MEMORY_V4_URL": settings.url, "MEMORY_V4_TOKEN_FILE": str(settings.token_file)},
        "next": nexts,
    }


# ---------------------------------------------------------------------------------------------------- main
_PREPARE_SEAMS = ("port_state", "probe", "timeout")
_VERIFY_SEAMS = ("port_state", "listeners", "probe", "health", "identity", "token_reader", "timeout")


def main(args, *, fragment_keys=(), environ=None, platform: str | None = None, **seams) -> tuple:
    """``memory-os-admin bridge prepare|verify`` -> ``(exit code, report)``. Order: Windows (D14) before anything;
    the settings (``settings_invalid``); the six relay timing variables (``relay_settings_invalid``, names only);
    then the subcommand. A foreign exception is ``bridge_failed`` with its listed class name only. While the command
    runs, no log record is emitted in the process (``relay.silenced_logging``): the mcp SDK, httpx and asyncio would
    otherwise print on standard error what a listener sent (a traceback holding the bytes of an invalid answer), and
    the command prints its one JSON report only (r1-borne-get-3)."""
    with silenced_logging():
        return _command(args, fragment_keys=fragment_keys, environ=environ, platform=platform, **seams)


def _command(args, *, fragment_keys, environ, platform, **seams) -> tuple:
    """The body of :func:`main` (same order, same reports)."""
    from .diagnostics import exception_label

    try:
        if _winfs.WINDOWS:
            raise BridgeRefused("bridge_unsupported_platform", "memory-os-admin bridge runs on macOS and Linux only in "
                                "this release (D14): nothing was read, nothing was contacted.", step="platform", rc=2)
        from .settings import URL_RULE, OpsSettings, RelayTimingError, relay_timing_refusal

        try:
            settings = OpsSettings.from_env()
        except ValueError:      # a fixed message: never the value (urlsplit may quote it)
            raise BridgeRefused("settings_invalid", f"{URL_RULE}; nothing was contacted.", step="settings",
                                rc=2) from None
        from . import relay

        try:
            relay.configure_from_env(environ)
        except RelayTimingError as refused:
            raise BridgeRefused("relay_settings_invalid", relay_timing_refusal(refused.names) + ".",
                                step="settings", rc=2, names=list(refused.names)) from None
        if args.bridge_cmd == "prepare":
            return prepare(settings, server_on=args.server_on, destination=args.ssh, port=args.port,
                           environ=environ, platform=platform,
                           **{key: value for key, value in seams.items() if key in _PREPARE_SEAMS})
        return verify(settings, expected=args.expect_store_instance_id, platform=platform,
                      fragment_keys=fragment_keys,
                      **{key: value for key, value in seams.items() if key in _VERIFY_SEAMS})
    except BridgeRefused as refused:
        return refused.result()
    except Exception as exc:  # noqa: BLE001 - never a traceback or the message of a foreign exception
        return 1, {"ok": False, "code": "bridge_failed", "step": "internal", "error": exception_label(exc)}
