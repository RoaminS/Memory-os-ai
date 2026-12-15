"""4.4.0, Lot 3 (MCP App SEP-1865; arbitrages A2, A3, A20/B8): the shared "UI client" of the tests of the server, the
relay and ``memory-os-admin ui``.

The official Python client (``mcp`` 1.30.0) never announces the ``io.modelcontextprotocol/ui`` extension
(``ClientSession.initialize`` builds its capabilities without ``extensions``): a client WITH that capability is spoken
here as raw JSON-RPC, over stdio (one process per session, so the capability is known to the server or the relay) and
over the stateless streamable HTTP transport (each POST is its own session: the capability is never known there, A3).

The capability is written here as a literal of the wire form, independent of ``memory_os_v4.mcp_app`` (the tests
compare the two). ``capabilities(ui=True)`` is the exact announcement; ``capabilities(ui=False)`` is a client without
it; any other dict is sent as given (malformed announcements).

Three ways to speak as such a client, for the server, the relay and the admin alike:

- ``stdio_exchange`` / ``stdio_session``: raw JSON-RPC lines with a real stdio child (``command``: the server by
  default, or a relay);
- ``ui_client_session_class()`` (``UiClientSession``): the official ``ClientSession`` whose ``initialize`` announces
  ``capabilities(ui)``, over any transport; ``memory_session(lowlevel_server, ui)``: such a session with a low-level
  ``Server`` run in this process over memory streams;
- ``http_rpc``: one JSON-RPC message POSTed to a stateless streamable HTTP endpoint (JSON or server-sent event).

Every child process gets a throwaway environment (``child_env``): ``MEMORY_V4_URL`` on an EPHEMERAL port,
``MEMORY_V4_TOKEN_FILE``, ``MEMORY_V4_OPS_DIR``, ``MEMORY_V4_DIR``, ``HOME``/``USERPROFILE`` below the given directory,
and an assertion refusing the production port 8765 (B8: ``ops/settings.py`` defaults to it, never rely on that).

THE ports a test never binds nor targets (Lot 5, review of Codex round 1, point B): ``FORBIDDEN_PORTS``, ONE set,
8765 (the production service, B8) and 8766 (the recommended port of the ssh bridge, D13). Every port this module
draws (``free_port``, hence ``child_env``: a forbidden port drawn by the OS stays bound while another is drawn, at most
``len(FORBIDDEN_PORTS) + 1`` draws, then ``ForbiddenPort``), every URL or port it produces (``child_env``), every URL
or port of the environment it gives a child (``assert_not_production``, hence the ``env`` of ``stdio_exchange``) and
the URL it posts to (``http_rpc``) is checked against that set, the refusal raised explicitly (``ForbiddenPort``, an
``AssertionError``; never an ``assert``, which ``-O`` removes). A port is read as its readers read it: ``int()`` (the
server's ``MEMORY_V4_PORT``), ``urlsplit`` (the product's ``validate_url``), ``urllib.request`` then ``http.client``
(``http_rpc``): a port '+8766' or '8_766', a URL port '+8766', '876_6' or '%38766', are 8766. The ``command`` of
``stdio_exchange`` is the caller's literal: it is not inspected.

Run as a script, it writes the sealed fixture of the plain catalog (Lot 3, step 0): ``tools/list`` as a client WITHOUT
the UI capability receives it from a real stdio server of this tree::

    PYTHONPATH=v4/src python v4/tests/ui_client_440.py write-plain-catalog <scratch dir> <out.json>
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

PRODUCTION_PORT = 8765
BRIDGE_PORT = 8766                      # the recommended port of the ssh bridge (D13)
FORBIDDEN_PORTS = frozenset({PRODUCTION_PORT, BRIDGE_PORT})     # THE set (module docstring): never bound nor targeted
UI_EXTENSION = "io.modelcontextprotocol/ui"
UI_MIME = "text/html;profile=mcp-app"
PROTOCOL_VERSION = "2025-06-18"
SRC = Path(__file__).resolve().parents[1] / "src"              # the v4/src of the tree under test
SERVER_COMMAND = (sys.executable, "-B", "-m", "memory_os_v4.server")


# ------------------------------------------------------------------------------------------------ environment
class ForbiddenPort(AssertionError):
    """A port or a URL in ``FORBIDDEN_PORTS``, refused before the network call it would lead to (the test fails)."""


def _port_number(port):
    """The port ``port`` names, read with ``int()`` as the server reads ``MEMORY_V4_PORT`` (``server.py``) and
    ``http.client`` the port of a host ('+8766', ' 8766 ', '08766' and '8_766' are 8766); None if it names none (a
    bool, another type, a string ``int()`` refuses: never refused here, never an error)."""
    if isinstance(port, bool) or not isinstance(port, (int, str)):
        return None
    try:
        return int(port)
    except ValueError:
        return None


def _refuse_port(port, role: str):
    """``port`` unchanged, unless it names a port of ``FORBIDDEN_PORTS`` (``_port_number``): ``ForbiddenPort``."""
    value = _port_number(port)
    if value in FORBIDDEN_PORTS:
        raise ForbiddenPort(f"{role}: port {value} is forbidden to the tests {sorted(FORBIDDEN_PORTS)}")
    return port


def _refuse_url(url, role: str):
    """``url`` unchanged, unless it names a port of ``FORBIDDEN_PORTS``: ``ForbiddenPort``. Three readings, each that
    of a reader of the URL: ``:<port>/`` or a final ``:<port>`` (B8); the explicit port of ``urlsplit`` (the product's
    ``validate_url``; it drops tabs and newlines first); the port ``urllib.request`` connects to (``http_rpc``: the
    percent-decoded host of ``Request``, whose port ``http.client.HTTPConnection`` reads with ``int()``; neither opens
    a connection)."""
    text = url if isinstance(url, str) else ""
    for port in sorted(FORBIDDEN_PORTS):
        if f":{port}/" in text or text.endswith(f":{port}"):
            raise ForbiddenPort(f"{role}: port {port} is forbidden to the tests {sorted(FORBIDDEN_PORTS)}: {text}")
    try:
        parsed = urllib.parse.urlsplit(text).port
    except ValueError:
        parsed = None
    _refuse_port(parsed, f"{role} {text}")
    try:
        host = urllib.request.Request(text).host
        connected = http.client.HTTPConnection(host).port if host else None
    except (ValueError, http.client.HTTPException):
        connected = None
    _refuse_port(connected, f"{role} {text}")
    return url


def free_port() -> int:
    """An ephemeral loopback port (bound on port 0, then released), never one of ``FORBIDDEN_PORTS``. A forbidden
    port drawn by the OS stays bound (so it cannot be drawn again) while another is drawn: at most
    ``len(FORBIDDEN_PORTS) + 1`` draws, then ``ForbiddenPort`` (no loop without a bound); every socket is closed."""
    held = []
    try:
        for _ in range(len(FORBIDDEN_PORTS) + 1):
            sock = socket.socket()
            held.append(sock)
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            if port not in FORBIDDEN_PORTS:
                return port
        raise ForbiddenPort(f"no allowed ephemeral port in {len(held)} draws {sorted(FORBIDDEN_PORTS)}")
    finally:
        for sock in held:
            sock.close()


def assert_not_production(env: dict) -> None:
    """B8: a child never points at the production service (port 8765), by URL or by port; nor at the recommended
    port of the ssh bridge (8766, D13): no port of ``FORBIDDEN_PORTS`` (``ForbiddenPort``, even under ``-O``)."""
    url = env.get("MEMORY_V4_URL", "")
    assert url and f":{PRODUCTION_PORT}/" not in url and not url.endswith(f":{PRODUCTION_PORT}"), url
    assert env.get("MEMORY_V4_PORT", "") != str(PRODUCTION_PORT)
    _refuse_url(url, "MEMORY_V4_URL")
    _refuse_port(env.get("MEMORY_V4_PORT", ""), "MEMORY_V4_PORT")


def child_env(base: Path, *, port: int | None = None, **extra) -> dict:
    """The throwaway environment of a child server, relay or admin (A20/B8), lexical profile by default. Its port is
    drawn by ``free_port``, or given (``port``, refused first if forbidden); the whole environment passes
    ``assert_not_production`` (``FORBIDDEN_PORTS``)."""
    if port is not None:
        _refuse_port(port, "child_env port")
    base = Path(base)
    home = base / "home"
    home.mkdir(parents=True, exist_ok=True)
    token = base / "token"
    if not token.exists():
        from memory_os_v4.ops.auth import create_token
        create_token(token)
    port = free_port() if port is None else port
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("MEMORY_V4_", "MEMORY_CACHE_DIR", "MEMORY_WORKSPACE"))}
    env.update({
        "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(home), "USERPROFILE": str(home),
        "MEMORY_V4_URL": f"http://127.0.0.1:{port}/mcp/", "MEMORY_V4_TOKEN_FILE": str(token),
        "MEMORY_V4_OPS_DIR": str(base / "ops"), "MEMORY_V4_DIR": str(base / "store"),
        "MEMORY_V4_RELAY_JOURNAL_DIR": str(base / "relay"), "MEMORY_V4_LOG_FILE": "-",
        "MEMORY_V4_RETRIEVAL_PROFILE": "lexical", "MEMORY_V4_STORE_BACKEND": "sqlite_s1",
        "MEMORY_V4_BUILD_COMMIT": "a" * 40, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
    })
    env.update({key: str(value) for key, value in extra.items()})
    assert_not_production(env)
    return env


# --------------------------------------------------------------------------------------------------- messages
def capabilities(ui=True) -> dict:
    """``True``: the exact announcement of the UI extension; ``False``: none; a dict: sent as given."""
    if ui is True:
        return {"extensions": {UI_EXTENSION: {"mimeTypes": [UI_MIME]}}}
    if ui is False:
        return {}
    return ui


def initialize(ui=True, *, request_id=1, name="ui-client-440") -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "method": "initialize",
            "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": capabilities(ui),
                       "clientInfo": {"name": name, "version": "0"}}}


INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def request(request_id: int, method: str, params: dict | None = None) -> dict:
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def call(request_id: int, name: str, arguments: dict | None = None) -> dict:
    return request(request_id, "tools/call", {"name": name, "arguments": arguments or {}})


# ------------------------------------------------------------------------------------- official client session
def ui_client_session_class():
    """``UiClientSession``: the official ``ClientSession`` whose ``initialize`` announces ``capabilities(ui)`` (the
    SDK's own ``initialize``, with the extension added). Usable over memory streams, ``stdio_client`` or the HTTP
    client. Built on demand so that this module imports nothing from ``mcp`` when run as a script."""
    import mcp.types as types
    from mcp import ClientSession
    from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS

    class UiClientSession(ClientSession):
        def __init__(self, *args, ui=True, **kwargs):
            super().__init__(*args, **kwargs)
            self._ui_announcement = capabilities(ui)

        async def initialize(self) -> types.InitializeResult:
            params = types.InitializeRequestParams(
                protocolVersion=types.LATEST_PROTOCOL_VERSION,
                capabilities=types.ClientCapabilities(**self._ui_announcement), clientInfo=self._client_info)
            result = await self.send_request(types.ClientRequest(types.InitializeRequest(params=params)),
                                             types.InitializeResult)
            if result.protocolVersion not in SUPPORTED_PROTOCOL_VERSIONS:
                raise RuntimeError(f"Unsupported protocol version from the server: {result.protocolVersion}")
            self._server_capabilities = result.capabilities
            await self.send_notification(types.ClientNotification(types.InitializedNotification()))
            return result

    return UiClientSession


def memory_session(lowlevel_server, ui=True):
    """An async context manager: ``lowlevel_server`` (an ``mcp`` low-level ``Server``: the server's, or a relay's) run
    over memory streams in this process (one session, like stdio: the capability is known), and an initialized
    ``UiClientSession`` announcing ``capabilities(ui)``. Yields (session, initialize result)."""
    import contextlib

    import anyio

    @contextlib.asynccontextmanager
    async def run():
        to_server, server_read = anyio.create_memory_object_stream(32)
        server_write, from_server = anyio.create_memory_object_stream(32)
        async with anyio.create_task_group() as group:
            group.start_soon(lowlevel_server.run, server_read, server_write,
                             lowlevel_server.create_initialization_options())
            async with ui_client_session_class()(from_server, to_server, ui=ui) as session:
                initialized = await session.initialize()
                yield session, initialized
            group.cancel_scope.cancel()

    return run()


# ------------------------------------------------------------------------------------------------------ stdio
def stdio_exchange(env: dict, messages: list, *, command=SERVER_COMMAND, timeout=120):
    """A REAL stdio child (server by default, or a relay): each message is written once the answer to the previous
    request has been read (by id); standard input is then closed. Returns (exit code, answers, standard error). Both
    pipes are drained by threads (portable: no ``select`` on a Windows pipe; a large standard error never blocks).
    ``env`` passes ``assert_not_production`` first; ``command`` (the caller's literal) is not inspected."""
    assert_not_production(env)
    process = subprocess.Popen(list(command), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    lines, chunks = queue.Queue(), []
    readers = [threading.Thread(target=lambda: [lines.put(line) for line in iter(process.stdout.readline, b"")],
                                daemon=True),
               threading.Thread(target=lambda: chunks.extend(iter(lambda: process.stderr.read(4096), b"")),
                                daemon=True)]
    for reader in readers:
        reader.start()
    answers = []
    try:
        for message in messages:
            process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
            process.stdin.flush()
            while "id" in message:
                answer = json.loads(lines.get(timeout=timeout))
                if answer.get("id") == message["id"]:
                    answers.append(answer)
                    break
        process.stdin.close()
        code = process.wait(timeout=timeout)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        for reader in readers:
            reader.join(timeout=30)
    return code, answers, b"".join(chunks).decode("utf-8", errors="replace")


def stdio_session(env: dict, ui, requests: list, *, command=SERVER_COMMAND, name="ui-client-440"):
    """``initialize`` (with ``capabilities(ui)``), ``notifications/initialized``, then ``requests`` (ids from 2).
    Returns (initialize result, [answer of each request], standard error); asserts a clean exit."""
    messages = [initialize(ui, name=name), INITIALIZED]
    messages += [{**message, "id": index} for index, message in enumerate(requests, 2)]
    code, answers, errors = stdio_exchange(env, messages, command=command)
    assert code == 0, errors[-3000:]
    assert [answer["id"] for answer in answers] == list(range(1, len(requests) + 2)), errors[-3000:]
    return answers[0]["result"], answers[1:], errors


# ------------------------------------------------------------------------------------------------------- HTTP
def http_rpc(url: str, token: str | None, message: dict, *, timeout=60):
    """One JSON-RPC message POSTed to a stateless streamable HTTP endpoint (its own session). Returns (HTTP status,
    the JSON-RPC answer or None). The answer may come as JSON or as one server-sent event. A ``url`` naming a port of
    ``FORBIDDEN_PORTS`` is refused before any connection (``ForbiddenPort``)."""
    _refuse_url(url, "http_rpc target")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": PROTOCOL_VERSION}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=json.dumps(message).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            status, body = response.status, response.read()
            kind = response.headers.get("content-type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, None
    return status, parse_answer(body, kind)


def parse_answer(body: bytes, content_type: str):
    """The JSON-RPC answer of a streamable HTTP response: a JSON body, or the ``data:`` of its server-sent event."""
    text = body.decode("utf-8")
    if content_type.startswith("application/json"):
        return json.loads(text) if text.strip() else None
    data = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
    answers = [json.loads(item) for item in data if item]
    return answers[-1] if answers else None


# ---------------------------------------------------------------------------------------- the plain catalog
def plain_catalog(env: dict) -> list:
    """``tools/list`` exactly as a client WITHOUT the UI capability receives it from a real stdio server."""
    _, answers, _ = stdio_session(env, False, [request(0, "tools/list")], name="plain-client-440")
    return answers[0]["result"]["tools"]


def fixture_bytes(tools: list) -> bytes:
    """The sealed form of a catalog: deterministic JSON, LF, UTF-8."""
    return (json.dumps(tools, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _main(argv: list) -> int:
    if len(argv) != 3 or argv[0] != "write-plain-catalog":
        print("usage: ui_client_440.py write-plain-catalog <scratch dir> <out.json>", file=sys.stderr)
        return 2
    scratch, out = Path(argv[1]), Path(argv[2])
    tools = plain_catalog(child_env(scratch))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(fixture_bytes(tools))
    import hashlib
    print(len(tools), hashlib.sha256(out.read_bytes()).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
