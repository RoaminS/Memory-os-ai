"""Client side of the SEC-1 HTTP contract (docs/HTTP_CLIENT_CONTRACT.md) and secure secret files.

Secrets (bearer token, backup key) live in owner-only files: regular, not a symlink, a single hard link, owned
by the current user, mode exactly 0600, bounded size. They are never printed, never passed on a command line or in
a URL, and only ever sent to the validated loopback URL — no proxy, no redirect.
"""

from __future__ import annotations

import os
import re
import secrets
import stat
import urllib.error
import urllib.request
from pathlib import Path

from .. import _winfs
from .settings import OpsSettings

_TOKEN_RE = re.compile(rb"[A-Za-z0-9_-]{43,256}")


class SecretFileError(ValueError):
    """A secret file is missing, unsafe or malformed (message never contains the secret)."""


def read_secret_file(path: Path, *, max_bytes: int, exact: int | None = None,
                     expected_identity: dict | None = None) -> bytes:
    """Strict read. With ``expected_identity`` (the metadata a preview recorded: device, inode, mode, owner, size, link
    count, modification and change dates), the file actually OPENED must still be that one (4.2.0, Codex r3)."""
    try:
        fd = _winfs.open(path, os.O_RDONLY | _winfs.O_NOFOLLOW | _winfs.O_NONBLOCK)
    except FileNotFoundError:
        raise
    except OSError as exc:  # ELOOP for a symlink, EACCES…
        raise SecretFileError(f"{path}: cannot be opened safely ({type(exc).__name__})") from None
    try:
        fh = os.fdopen(fd, "rb")
    except OSError as exc:  # 4.5.0 (Lot 2, v7): a directory: an unusable file like the others, never a lost server
        os.close(fd)
        raise SecretFileError(f"{path}: cannot be read ({type(exc).__name__})") from None
    with fh:
        info = os.fstat(fh.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or not _winfs.is_private(info, mode=0o600, fd=fh.fileno())
            or info.st_nlink != 1
        ):
            raise SecretFileError(f"{path}: must be a regular file, owned by this user, mode 0600, one link")
        # POSIX keys "mode"/"uid"; on Windows "acl"/"owner" (``_winfs.owner_fields``, same as the preview's).
        if expected_identity is not None and expected_identity != {
                "kind": "file", **_winfs.owner_fields(info, fd=fh.fileno()), "dev": info.st_dev,
                "ino": info.st_ino, "size": info.st_size, "nlink": info.st_nlink, "mtime_ns": info.st_mtime_ns,
                "ctime_ns": info.st_ctime_ns}:
            raise SecretFileError(f"{path}: not the file that was checked (changed since); nothing used")
        try:
            data = fh.read(max_bytes + 1)
        except OSError as exc:
            raise SecretFileError(f"{path}: cannot be read ({type(exc).__name__})") from None
    if len(data) > max_bytes or (exact is not None and len(data) != exact):
        raise SecretFileError(f"{path}: unexpected size")
    return data


def write_secret_file(path: Path, data: bytes) -> None:
    """Create exclusively (never overwrite) with mode 0600, fsync the file and its directory. Every missing parent is
    created 0700 itself (``mkdir(parents=True)`` would give the intermediate ones the umask's mode; Codex 4.2.0 r3)."""
    make_private_parents(path)
    fd = _winfs.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _winfs.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    _winfs.sync_dir(path.parent)


def make_private_parents(path: Path) -> None:
    """Create each missing parent of ``path`` with mode 0700 (never more permissive: the umask can only remove bits);
    the umask of the process is never changed."""
    missing = []
    for parent in Path(path).parents:
        if os.path.lexists(parent):
            break
        missing.append(parent)
    for parent in reversed(missing):
        try:
            _winfs.mkdir_private(parent)                # Windows: protected DACL of the current user
        except FileExistsError:
            pass                                    # created concurrently: the caller's checks judge it


def read_token(path: Path) -> str | None:
    """The bearer token, or None when the file does not exist. Unsafe or malformed files raise."""
    try:
        raw = read_secret_file(path, max_bytes=257)
    except FileNotFoundError:
        return None
    raw = raw[:-1] if raw.endswith(b"\n") else raw
    if not _TOKEN_RE.fullmatch(raw):
        raise SecretFileError(f"{path}: invalid token format")
    return raw.decode("ascii")


def create_token(path: Path) -> bool:
    """Create a 256-bit token file if missing (True). An existing file is validated, never overwritten (False);
    an unsafe or malformed existing file raises."""
    if path.exists() or _winfs.is_link(path):
        read_token(path)
        return False
    write_secret_file(path, (secrets.token_urlsafe(32) + "\n").encode("ascii"))
    return True


def auth_headers(settings: OpsSettings | None = None, *, pinned_token: str | None = None) -> dict[str, str]:
    """The auth header, the token read from ``settings.token_file`` at each call. ``pinned_token`` (4.4.0, Lot 5:
    ``bridge verify`` only): a token its caller already read ONCE, used as is; the file is then not read at all."""
    if pinned_token is not None:
        if not pinned_token:      # cr6-verif: a pinned token is never empty (no header, nothing sent)
            raise SecretFileError("token_missing: nothing sent")
        return {"Authorization": f"Bearer {pinned_token}"}
    settings = settings or OpsSettings.from_env()
    token = read_token(settings.token_file)
    return {"Authorization": f"Bearer {token}"} if token else {}


# 4.4.0 (Lot 5, r1-borne-get-2): the memory server never compresses an answer, but httpx decodes whatever content coding
# the PEER declares (gzip, deflate, stacked as "deflate, deflate"), whatever the request accepted, synchronously and
# without any cap: a few hundred bytes become gigabytes before any deadline can act. A client of the server asks for
# ``identity`` and refuses any other coding at the headers, before a byte of the body is read (``content_coded``).
IDENTITY_CODING = "identity"


def content_coded(headers) -> bool:
    """True when ``headers`` (``httpx.Headers``) declare a content coding other than ``identity``: any token of any
    ``Content-Encoding`` field (comma-separated, case and spaces ignored). The one rule of the clients of the server
    (``http_client``, ``ssh_bridge``)."""
    return any(token.strip().lower() not in ("", IDENTITY_CODING)
               for value in headers.get_list("content-encoding") for token in value.split(","))


async def refuse_coded_answer(response) -> None:
    """The response hook of :func:`http_client`: httpx runs it on the status line and headers, before any read of the
    body, streamed or not. A coded answer raises ``httpx.DecodingError`` (a fixed text, never a received value): its
    body is never read nor decoded; the request fails as a lost transport (``upstream_unavailable``)."""
    import httpx

    if content_coded(response.headers):
        raise httpx.DecodingError("coded answer refused (a Content-Encoding other than identity); its body was not "
                                  "read", request=response.request)


def http_client(settings: OpsSettings | None = None, *, pinned_token: str | None = None):
    """``httpx.AsyncClient`` with the auth header and ``Accept-Encoding: identity``, ignoring proxy environment, never
    following redirects (4.5.0, v6: ``max_redirects=0`` too, the one bound that ``mcp`` 1.30 reads when it follows a
    redirect of the same origin by itself, which posted a mutation again, up to 20 times); an answer that declares
    another content coding is refused at its headers (:func:`refuse_coded_answer`). ``pinned_token``: see
    :func:`auth_headers` (no read of the token file)."""
    import ssl

    import httpx

    return httpx.AsyncClient(
        # 4.5.0 (Lot 2): the URL is always plain HTTP on a loopback host (``validate_url``). httpx would still load every
        # certificate authority of the machine for each client (about 25 ms); this context trusts none: any TLS fails.
        verify=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        headers={**auth_headers(settings, pinned_token=pinned_token), "Accept-Encoding": IDENTITY_CODING},
        timeout=httpx.Timeout(30.0, read=300.0),
        trust_env=False,
        follow_redirects=False,
        max_redirects=0,
        event_hooks={"response": [refuse_coded_answer]},
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # never forward the bearer token elsewhere
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def http_get(url: str, settings: OpsSettings | None = None, timeout: float = 3.0) -> tuple[int, bytes]:
    """GET on the local server with auth; returns (status, body), status -1 when unreachable. 4.5.0 (Lot 2): the body of
    a refusal too (``/ready`` says why it answers 503), b"" when it cannot be read."""
    settings = settings or OpsSettings.from_env()
    req = urllib.request.Request(url, headers=auth_headers(settings))  # noqa: S310 - the server URL of the settings, no proxy, no redirect
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(65536)
    except urllib.error.HTTPError as exc:
        try:
            with exc:
                return exc.code, exc.read(65536)
        except Exception:
            return exc.code, b""
    except Exception:
        return -1, b""


def _object(body: bytes) -> dict:
    import json

    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def health_ok(settings: OpsSettings | None = None, timeout: float = 2.0) -> bool:
    """The server answers and its store is open. A server of 4.5.0 opens its port before its store and says so in
    ``engine_state``; an older one (no such field) had loaded everything by the time its port was open."""
    settings = settings or OpsSettings.from_env()
    try:
        status, body = http_get(settings.health_url, settings, timeout)
    except SecretFileError:
        return False
    return status == 200 and _object(body).get("engine_state") != "starting"


def ready_state(settings: OpsSettings | None = None, timeout: float = 10.0) -> tuple[int, str | None, bool]:
    """``(status of /ready, its reason, store_checked)``; (-1, None, False) without an answer, reason None when it
    cannot be read. ``store_checked`` (4.5.0, v5): the answer says, with the literal ``true``, that it proved the store;
    an older server never says it."""
    settings = settings or OpsSettings.from_env()
    try:
        status, body = http_get(settings.ready_url, settings, timeout)
    except SecretFileError:
        return -1, None, False
    data = _object(body)
    reason = data.get("reason")
    return (status, reason if isinstance(reason, str) and re.fullmatch(r"[a-z_]{1,64}", reason) else None,
            data.get("store_checked") is True)


def ready_reason(settings: OpsSettings | None = None, timeout: float = 10.0) -> tuple[int, str | None]:
    """``(status of /ready, its reason)``; (-1, None) without an answer, reason None when it cannot be read."""
    return ready_state(settings, timeout)[:2]


def ready_ok(settings: OpsSettings | None = None, timeout: float = 10.0) -> bool:
    """4.5.0 (Lot 2): the server is ready to serve, judged on ``/ready`` (which audits the store: several seconds on a
    large one), whatever its version, since an update may leave an older server in place for a while:

    - 200: ready; 503 ``build_unqualified``: the identity of the code is not qualified, the service itself is ready;
    - 404: a server older than ``/ready`` (before 4.0.1): ``/health`` is all there is;
    - 503 ``engine_not_loaded``: a server started without ``--warm`` opens its engine at the first call, so it is as
      ready as it will be: ``/health``;
    - any other 503 (``starting``, ``store_ready``, ``retrieval_loading``, ``retrieval_unavailable``, ``engine_busy``,
      an integrity refusal), no answer: not ready."""
    settings = settings or OpsSettings.from_env()
    status, reason = ready_reason(settings, timeout)
    if status == 404 or status == 503 and reason == "engine_not_loaded":
        return health_ok(settings)
    return status == 200 or status == 503 and reason == "build_unqualified"


SERVER_NAME = "memory-os-v4"


def responder_pid(payload) -> int | None:
    """PID of the process that produced a ``/health`` or ``/ready`` answer, or None.

    Only for an answer that says ``ok`` is true and names itself ``memory-os-v4`` with an integer
    ``pid`` > 0. Anything else (another server, an older build without ``pid``, a body that is
    not an object) identifies nobody: None, which never equals an attested process.
    """
    if not isinstance(payload, dict) or payload.get("ok") is not True or payload.get("server") != SERVER_NAME:
        return None
    pid = payload.get("pid")
    return pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 else None


def health_responder_pid(settings: OpsSettings | None = None, timeout: float = 2.0) -> int | None:
    """``responder_pid`` of ``GET /health`` (HTTP 200 only); None when unreachable or unidentified."""
    import json

    settings = settings or OpsSettings.from_env()
    try:
        status, body = http_get(settings.health_url, settings, timeout)
        return responder_pid(json.loads(body)) if status == 200 else None
    except (SecretFileError, ValueError, TypeError, RecursionError):
        return None


async def call_tool(name: str, arguments: dict, settings: OpsSettings | None = None) -> dict:
    """One authenticated MCP tool call; returns the decoded JSON payload."""
    import json

    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    settings = settings or OpsSettings.from_env()
    async with http_client(settings) as hc, streamable_http_client(settings.url, http_client=hc) as (r, w, _):
        async with ClientSession(r, w) as session:
            await session.initialize()
            res = await session.call_tool(name, arguments)
            if res.isError:
                raise RuntimeError(res.content[0].text if res.content else f"{name} failed")
            return json.loads(res.content[0].text)
