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
"""
from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
import re
import stat

from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import _winfs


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
    container_wildcard = host == "0.0.0.0" and container_listen_allowed(environ, exists)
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


class LocalHTTPGuard:
    """Protect all HTTP routes, including /health, before MCP/engine dispatch."""

    def __init__(self, app, *, settings: TransportSecuritySettings, token: bytes, engine=lambda: None):
        self.app = app
        self._engine = engine       # () -> the engine once its store is open, else None
        self.security = TransportSecurityMiddleware(settings)
        self._token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        headers = scope.get("headers", [])
        if any(sum(key.lower() == name for key, _ in headers) > 1
               for name in (b"host", b"origin", b"authorization")):
            await JSONResponse({"error": "Ambiguous security headers"}, status_code=400)(scope, receive, send)
            return
        response = await self.security.validate_request(request, is_post=request.method == "POST")
        if response is not None:
            await response(scope, receive, send)
            return
        authorization = request.headers.get("authorization", "")
        scheme, separator, value = authorization.partition(" ")
        if (not separator or scheme.lower() != "bearer"
                or not hmac.compare_digest(value.encode("utf-8"), self._token)):
            await JSONResponse({"error": "Unauthorized"}, status_code=401,
                               headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
            return
        answer = send

        async def send(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", ()), (
                    EXPECTED_STORE_CONTRACT_HEADER.lower().encode("ascii"), EXPECTED_STORE_CONTRACT.encode("ascii"))]}
            await answer(message)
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
        await self.app(scope, receive, send)
