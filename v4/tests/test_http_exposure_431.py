"""4.3.1 (contract 4.3.1, D5): non-exposure of the real local HTTP application to the starlette advisories of 4.3.0,
and the AES-GCM backup format across the cryptography upgrade.

Starlette advisories closed by the 4.3.1 lock, and why the application never reached them (contract 4.3.1 §2):
- GHSA-86qp-5c8j-p5mr (malformed Host poisons ``request.url.path``) and GHSA-jp82-jpqv-5vv3 (authority poisons
  ``request.url.hostname``): the guard compares the Host header with an EXACT list of loopback authorities before any
  dispatch; nothing routes on ``request.url``.
- GHSA-x746-7m8f-x49c (``HTTPEndpoint`` dispatches arbitrary methods through ``getattr``): no ``HTTPEndpoint``.
- GHSA-wqp7-x3pw-xc5r (UNC paths in ``StaticFiles``, Windows): no ``StaticFiles``.
- GHSA-82w8-qh3p-5jfq (``request.form()`` limits ignored for urlencoded bodies): ``request.form()`` is never called.
The checks run against the application built by ``server._build_http_app`` (ASGI, raw scopes, so that malformed
headers reach it untouched) and against a real uvicorn server on the loopback (raw bytes on a TCP socket).
"""
from __future__ import annotations

import asyncio
import errno
import json
import os
import socket
import threading
from contextlib import asynccontextmanager

import pytest

from memory_os_v4 import _winfs, server

TOKEN = b"synthetic-test-token-" + b"y" * 32
PORT = 8765          # only the value checked by the guard (allowed authorities); nothing listens on it


@pytest.fixture
def token_file(tmp_path):
    # CI windows-p1 (741b3dd): chmod(0o600) does not make a file private on Windows, where load_http_token checks the
    # private DACL (_winfs.is_private); the product's own private creation does, on every platform. Only the set-up of
    # this VALID token changes: the refusals of non-private token files are tested elsewhere, unchanged.
    path = tmp_path / "token"
    fd = _winfs.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(TOKEN + b"\n")
    return path


@asynccontextmanager
async def application(tmp_path, token_file, monkeypatch, port=PORT):
    from memory_os_v4.config import Config
    from memory_os_v4.memory import MemoryV4

    # 4.3.1 Point A (Romain, decision 4b): the explicit LEXICAL profile, so that these checks run identically in the
    # lexical cells (no ML package) and in the semantic one; the HTTP surface does not depend on the profile.
    engine = MemoryV4(config=Config.lexical(data_dir=str(tmp_path / "store")))
    monkeypatch.setattr(server, "_engine", engine)
    monkeypatch.setenv("MEMORY_V4_TOKEN_FILE", str(token_file))
    monkeypatch.setenv("MEMORY_V4_PROJECT", "exposure-test")
    monkeypatch.setenv("MEMORY_V4_RETRIEVAL_PROFILE", "lexical")
    app = server._build_http_app("127.0.0.1", port)
    calls = []
    inner = app.app

    async def recorder(scope, receive, send):
        if scope["type"] == "http":
            calls.append((scope["method"], scope["path"]))
        await inner(scope, receive, send)

    app.app = recorder
    try:
        async with inner.router.lifespan_context(inner):
            yield app, inner, calls, engine
    finally:
        engine.close()


def snapshot(engine):
    return {p.name: p.read_bytes() for p in engine.store.data_dir.iterdir() if p.is_file()}


async def asgi(app, method, path, headers, body=b""):
    """One request through the ASGI application with a RAW scope: headers are sent exactly as given."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "scheme": "http", "path": path, "raw_path": path.encode("latin-1"), "query_string": b"",
             "root_path": "", "headers": [(k.encode("latin-1"), v.encode("latin-1")) for k, v in headers],
             "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", PORT)}
    chunks = [body]
    sent = {"status": None, "body": b""}

    async def receive():
        return {"type": "http.request", "body": chunks.pop(0) if chunks else b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            sent["status"] = message["status"]
        elif message["type"] == "http.response.body":
            sent["body"] += message.get("body", b"")

    await app(scope, receive, send)
    return sent["status"], sent["body"]


def auth(host=f"127.0.0.1:{PORT}", **extra):
    headers = [("host", host), ("authorization", "Bearer " + TOKEN.decode())]
    return headers + list(extra.items())


# --- application shape ---------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_routes_have_neither_httpendpoint_nor_staticfiles(tmp_path, token_file, monkeypatch):
    from starlette.endpoints import HTTPEndpoint
    from starlette.routing import Mount, Route
    from starlette.staticfiles import StaticFiles

    async with application(tmp_path, token_file, monkeypatch) as (_, inner, _, _):
        routes = inner.routes
        assert [(type(r).__name__, r.path) for r in routes] == [("Route", "/health"), ("Route", "/ready"),
                                                                 ("Mount", "/mcp")]
        for route in routes:
            target = route.endpoint if isinstance(route, Route) else route.app
            assert not isinstance(target, StaticFiles)
            assert not (isinstance(target, type) and issubclass(target, HTTPEndpoint))
        assert all(isinstance(r, (Route, Mount)) for r in routes)


# --- Host / authority (GHSA-86qp-5c8j-p5mr, GHSA-jp82-jpqv-5vv3) ----------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("host", [
    f"127.0.0.1:{PORT}/mcp", f"127.0.0.1:{PORT}/../mcp", f"127.0.0.1:{PORT}?x=1", f"127.0.0.1:{PORT}#frag",
    f"127.0.0.1:{PORT}@attacker.invalid", f"attacker.invalid@127.0.0.1:{PORT}", f"127.0.0.1:{PORT}:1",
    f" 127.0.0.1:{PORT}", f"127.0.0.1:{PORT} ", f"127.0.0.1:{PORT}\\evil", "127.0.0.1", f"[::1]:{PORT}x", "",
])
async def test_malformed_or_poisoned_host_is_refused_before_any_dispatch(tmp_path, token_file, monkeypatch, host):
    async with application(tmp_path, token_file, monkeypatch) as (app, _, calls, engine):
        before = snapshot(engine)
        for method, path in (("GET", "/health"), ("GET", "/ready"), ("POST", "/mcp/")):
            status, body = await asgi(app, method, path, auth(host=host, **{"content-type": "application/json"}),
                                      b'{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}')
            assert status in (400, 421), (host, path, status)
            assert TOKEN not in body
        assert calls == [] and snapshot(engine) == before


@pytest.mark.asyncio
async def test_exact_authorities_still_reach_the_application(tmp_path, token_file, monkeypatch):
    async with application(tmp_path, token_file, monkeypatch) as (app, _, calls, _):
        for host in (f"127.0.0.1:{PORT}", f"localhost:{PORT}", f"[::1]:{PORT}"):
            status, body = await asgi(app, "GET", "/health", auth(host=host))
            assert status == 200 and json.loads(body)["ok"] is True
        assert calls == [("GET", "/health")] * 3


# --- arbitrary methods (GHSA-x746-7m8f-x49c) -------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["PROPFIND", "TRACE", "CONNECT", "dispatch", "__init__", "method_not_allowed",
                                    "get", "HEAD_", "X" * 64])
async def test_arbitrary_methods_never_reach_a_handler(tmp_path, token_file, monkeypatch, method):
    async with application(tmp_path, token_file, monkeypatch) as (app, _, _, engine):
        before = snapshot(engine)
        for path in ("/health", "/ready"):
            status, body = await asgi(app, method, path, auth())
            assert status in (400, 405), (method, path, status)
            assert b'"ok"' not in body
        assert snapshot(engine) == before


# --- StaticFiles / UNC paths (GHSA-wqp7-x3pw-xc5r) -------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["//attacker.invalid/share/x", "/\\\\attacker.invalid\\share\\x", "/C:/Windows/win.ini",
                                  "/..%2f..%2fetc%2fpasswd", "/static/x", "/health/../mcp"])
async def test_file_like_paths_are_not_served(tmp_path, token_file, monkeypatch, path):
    async with application(tmp_path, token_file, monkeypatch) as (app, _, _, _):
        status, body = await asgi(app, "GET", path, auth())
        assert status in (400, 404, 405, 406, 421), (path, status)
        assert b"root:" not in body and b"[fonts]" not in body


# --- form bodies (GHSA-82w8-qh3p-5jfq) -------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("content_type", ["application/x-www-form-urlencoded", "multipart/form-data; boundary=x"])
async def test_form_bodies_are_never_parsed(tmp_path, token_file, monkeypatch, content_type):
    from starlette.requests import Request

    form_calls = []

    def never(self, *args, **kwargs):           # Codex Lot 1 r1: record, then require zero calls (an exception could
        form_calls.append((self.method, self.url.path))   # be swallowed by a handler)
        raise AssertionError("request.form() must never be called")

    monkeypatch.setattr(Request, "form", never)
    body = b"a=1&" * (1 << 20)          # 4 MiB of fields, far above any form limit
    async with application(tmp_path, token_file, monkeypatch) as (app, _, _, engine):
        before = snapshot(engine)
        status, _ = await asgi(app, "POST", "/mcp/",
                               auth(**{"content-type": content_type, "accept": "application/json, text/event-stream"}),
                               body)
        assert status in (400, 406, 415), status
        assert snapshot(engine) == before and engine.store.all() == []
    assert form_calls == []


# --- real uvicorn server on the loopback ------------------------------------------------------------------------
def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _raw(port: int, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        try:
            sock.sendall(request)
        except (BrokenPipeError, ConnectionResetError):
            pass                         # the server answered and closed before reading the whole body
        else:
            try:
                sock.shutdown(socket.SHUT_WR)
            except (BrokenPipeError, ConnectionResetError):
                pass                     # same early close, seen at shutdown()
            except OSError as exc:       # macOS: shutdown() after that early close raises ENOTCONN (Point A v4, py313)
                if exc.errno != errno.ENOTCONN:
                    raise
        data = b""
        try:
            while chunk := sock.recv(65536):
                data += chunk
        except ConnectionResetError:
            pass
    return data


def _answer_before_body(port: int, head: bytes) -> bytes:
    """The answer to a request whose head announces a body (``Content-Length``) that is NEVER sent, read to EOF.

    CI-J0 (windows-p1, 4.4.0): with the whole body sent, the server answers from the head and closes with the body
    unread, so its system resets the connection (RST). macOS and Linux still hand the client the answer received
    before the reset; Windows discards it (recv fails with WSAECONNRESET) whenever the reset arrives before the client
    reads, so the answer read was empty (b"") at random. Here nothing is left unread on the server: its close is
    graceful on every system. A server that waited for the body before answering (that read or parsed it) never
    answers: the read times out and the test fails."""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(head)
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    return data


def test_real_loopback_server_refuses_poisoned_requests(tmp_path, token_file, monkeypatch):
    import uvicorn

    port = _free_port()
    ready = threading.Event()
    box = {}

    def run():
        async def main():
            async with application(tmp_path, token_file, monkeypatch, port=port) as (app, _, calls, engine):
                config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
                srv = uvicorn.Server(config)
                box.update(server=srv, calls=calls, engine=engine, before=snapshot(engine))
                task = asyncio.create_task(srv.serve())
                while not srv.started:
                    await asyncio.sleep(0.01)
                ready.set()
                await task
                box["after"] = snapshot(engine)
        asyncio.run(main())

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert ready.wait(20)
    try:
        bearer = b"Authorization: Bearer " + TOKEN + b"\r\n"
        good = _raw(port, b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:" + str(port).encode() + b"\r\n" + bearer +
                    b"Connection: close\r\n\r\n")
        assert good.startswith(b"HTTP/1.1 200")
        poisoned = [
            b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:" + str(port).encode() + b"/mcp\r\n",
            b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:" + str(port).encode() + b"@attacker.invalid\r\n",
            b"GET /health HTTP/1.1\r\nHost: attacker.invalid\r\n",
            b"GET /health HTTP/1.1\r\n",                                    # no Host
            b"PROPFIND /health HTTP/1.1\r\nHost: 127.0.0.1:" + str(port).encode() + b"\r\n",
            b"GET //attacker.invalid/share/x HTTP/1.1\r\nHost: 127.0.0.1:" + str(port).encode() + b"\r\n",
        ]
        for head in poisoned:
            answer = _raw(port, head + bearer + b"Connection: close\r\n\r\n")
            status = int(answer.split(b" ", 2)[1]) if answer.startswith(b"HTTP/1.1 ") else 0
            assert status in (400, 404, 405, 421), (head, answer[:80])
            assert b'"ok": true' not in answer and b'"ok":true' not in answer
        # Codex Lot 1 r1 (blocking): a duplicated Host and a missing Authorization, on the real server, refused before
        # any dispatch (/ready is used only here, so that the recorded calls prove it).
        host_line = b"Host: 127.0.0.1:" + str(port).encode() + b"\r\n"
        for request in (b"GET /ready HTTP/1.1\r\n" + host_line + host_line + bearer + b"Connection: close\r\n\r\n",
                        b"GET /ready HTTP/1.1\r\n" + host_line + b"Host: attacker.invalid\r\n" + bearer +
                        b"Connection: close\r\n\r\n",
                        b"GET /ready HTTP/1.1\r\n" + host_line + b"Connection: close\r\n\r\n",
                        b"GET /ready HTTP/1.1\r\n" + host_line + b"Authorization: Bearer wrong\r\nConnection: close\r\n\r\n",
                        b"GET /ready HTTP/1.1\r\n" + host_line + bearer + bearer + b"Connection: close\r\n\r\n"):
            answer = _raw(port, request)
            status = int(answer.split(b" ", 2)[1]) if answer.startswith(b"HTTP/1.1 ") else 0
            assert status in (400, 401), (request[:60], answer[:80])
            assert TOKEN not in answer
        # The 1 MiB urlencoded form is refused from the head alone: the answer comes before any byte of the body.
        form = b"a=1&" * (256 * 1024)
        answer = _answer_before_body(port, b"POST /mcp/ HTTP/1.1\r\nHost: 127.0.0.1:" + str(port).encode() + b"\r\n" +
                                     bearer + b"Content-Type: application/x-www-form-urlencoded\r\n"
                                     b"Accept: application/json, text/event-stream\r\n"
                                     b"Content-Length: " + str(len(form)).encode() + b"\r\nConnection: close\r\n\r\n")
        assert answer.startswith(b"HTTP/1.1 "), answer[:80]
        assert int(answer.split(b" ", 2)[1]) in (400, 406, 415), answer[:80]
        assert b'"ok": true' not in answer and b'"ok":true' not in answer
    finally:
        box["server"].should_exit = True
        thread.join(20)
    assert not thread.is_alive()
    assert box["after"] == box["before"] and box["engine"].store.all() == []
    # Only the exact-authority requests pass the guard (the good GET, PROPFIND -> 405, the // path -> 404);
    # the poisoned hosts and the form POST never reach the application.
    # The duplicated Host, the missing or wrong Authorization and the duplicated Authorization never reach it either.
    assert box["calls"] == [("GET", "/health"), ("PROPFIND", "/health"), ("GET", "//attacker.invalid/share/x")]


# --- AES-GCM across the cryptography upgrade --------------------------------------------------------------------
KEY = bytes(range(32))
NONCE = bytes(range(100, 112))
PLAIN = b"memory-os-ai 4.3.1 D5 known answer: backup payload \x00\x01\xff"
# Computed with cryptography 46.0.5 (the 4.3.0 lock): AESGCM(KEY).encrypt(NONCE, PLAIN, b"MOSB1"), i.e. ciphertext | tag.
KNOWN = bytes.fromhex("257eb3090b907bf14d4f3e81fa5144ce6cf3264ebe4c981cc8a6c2689acdd63ff19b7ae02e73f86f8883584f9c3ba6a0"
                      "7a3fb8e721b535cf8a7f3f77435a32256d88fd23bba0")


def test_backup_known_answer_is_stable_across_cryptography_versions():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from memory_os_v4.ops import backup

    assert AESGCM(KEY).encrypt(NONCE, PLAIN, backup.MAGIC) == KNOWN
    archive_430 = backup.MAGIC + NONCE + KNOWN          # a 4.3.0 backup blob of this payload
    assert backup.decrypt(archive_430, KEY) == PLAIN


def test_backup_round_trip_and_tamper_detection():
    from cryptography.exceptions import InvalidTag
    from memory_os_v4.ops import backup

    blob = backup.encrypt(PLAIN, KEY)
    assert blob[:5] == backup.MAGIC and backup.decrypt(blob, KEY) == PLAIN
    for index in (5, 17, len(blob) - 1):                 # nonce, ciphertext, tag
        tampered = bytearray(blob)
        tampered[index] ^= 1
        with pytest.raises(InvalidTag):
            backup.decrypt(bytes(tampered), KEY)
    with pytest.raises(InvalidTag):
        backup.decrypt(blob, bytes(32))


def test_encrypted_archive_build_and_unpack_round_trip(tmp_path):
    """Codex Lot 1 r1 (non-blocking): the real writer (``build``, ``finish()`` included) and the real reader
    (``unpacked``), plus the one-shot AES-GCM view of the same file and tamper detection by the reader."""
    import sqlite3
    import tarfile
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from memory_os_v4.ops import sqlite_archive
    from memory_os_v4.ops.backup import BackupError

    class Limits:
        db = manifest = unpacked = 1 << 26

        def check(self, size, label):
            assert size < 1 << 26, label

    database = tmp_path / "store.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("create table t (x text)")
        connection.execute("insert into t values ('Neptune')")
    connection.close()
    manifest = {"kind": "d5-test", "items": 1}
    archive = tmp_path / "archive.mosb"
    sqlite_archive.build(database, manifest, archive, KEY, Limits(), lambda: None)
    blob = archive.read_bytes()
    assert blob[:5] == sqlite_archive.MAGIC
    clear_one_shot = AESGCM(KEY).decrypt(blob[5:17], blob[17:], sqlite_archive.MAGIC)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    with sqlite_archive.unpacked(archive, KEY, Limits(), lambda: None, scratch) as clear:
        data = clear.read()
    import gzip
    assert gzip.decompress(clear_one_shot) == data
    import io
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        names = {m.name.rsplit("/", 1)[-1]: tar.extractfile(m).read() for m in tar.getmembers()}
    assert json.loads(names["MANIFEST.json"]) == manifest and names["store.sqlite3"] == database.read_bytes()
    tampered = tmp_path / "tampered.mosb"
    raw = bytearray(blob)
    raw[len(raw) // 2] ^= 1
    tampered.write_bytes(bytes(raw))
    with pytest.raises(BackupError, match="authentication failed"):
        with sqlite_archive.unpacked(tampered, KEY, Limits(), lambda: None, scratch):
            pass
