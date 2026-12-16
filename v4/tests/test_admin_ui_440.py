"""4.4.0, Lot 3 (chantier 2; D7, D8, D24; arbitrages A16, A20, A30): ``memory-os-admin ui`` in this process.

The ASGI application of ``ops/admin_ui.py`` is driven with RAW scopes (headers, paths and bodies exactly as given),
an injected clock and a recording gateway: what this module proves is decided BEFORE the upstream (the guards, the
one-time link, the session, the allow-list, the headers); every refusal shows that the gateway was never called. The
gateway itself (provenance, preflight refusals, failures), the compatibility checks, the refusals before any
upstream contact, the listener, the browser policy and the command line are tested on their own. The real processes
(a real lexical service upstream, a real admin) are in ``test_admin_ui_http_440.py``.

Lexical, portable; the two native tests follow the convention of ``test_logfile_440.py`` (the other system's test is
removed at the end of the module, never skipped). No marker: ``asyncio_mode = auto``.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import socket
from dataclasses import dataclass
from types import SimpleNamespace

import mcp.types as types
import pytest

from memory_os_v4 import __version__, mcp_app
from memory_os_v4.ops import admin_ui, cli
from memory_os_v4.ops.durable_relay import MUTATIONS, READS, DurableRelay, PreflightRefusal
from memory_os_v4.ops.settings import OpsSettings

WINDOWS = os.name == "nt"
PORT = 51234                                   # only the value the guards compare with; nothing listens on it
AUTHORITY = f"127.0.0.1:{PORT}"
ORIGIN = f"http://{AUTHORITY}"
NONCE = "Ab3_-" * 8 + "xyz"                    # 43 characters of the link alphabet
OTHER_NONCE = "Zz9_-" * 8 + "abc"
COOKIE = f"mos_ui_{PORT}"
MARKER = "MARKER-must-never-be-echoed"
REVISION = "a" * 64
COMMON = {"cache-control": "no-store", "x-content-type-options": "nosniff", "referrer-policy": "no-referrer",
          "cross-origin-resource-policy": "same-origin"}


# --------------------------------------------------------------------------------------------------- harness
class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class RecordingGateway:
    """Stands for the upstream: records every call; a test that proves a refusal checks it stayed empty."""

    def __init__(self, result=None, error=None):
        self.calls = []
        self.result = result if result is not None else {"content": [{"type": "text", "text": "{}"}],
                                                         "structuredContent": {"ok": True}, "isError": False}
        self.error = error

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if self.error is not None:
            raise self.error
        return self.result


@dataclass
class Ui:
    app: admin_ui.AdminUiApp
    state: admin_ui.UiState
    gateway: RecordingGateway
    clock: Clock
    lines: list
    replies: list


@dataclass
class Reply:
    status: int
    headers: list
    body: bytes

    def json(self):
        return json.loads(self.body)

    def values(self, name):
        return [value for key, value in self.headers if key == name]


@pytest.fixture
def ui():
    clock, lines = Clock(), []
    state = admin_ui.UiState(PORT, NONCE, project="proj", clock=clock, say=lines.append)
    gateway = RecordingGateway()
    state.arm()
    return Ui(admin_ui.AdminUiApp(state, admin_ui.Pages.load(), gateway), state, gateway, clock, lines, [])


async def request(ui, method, path, *, body=None, headers=(), host=AUTHORITY, query=b"", auto=True, chunks=None,
                  pause=False):
    """One request with a RAW scope. ``auto`` adds, for a POST, the exact Origin, the JSON content type and the
    length (unless the test names them). Every reply is checked for the common headers and the absence of CORS."""
    raw = [] if host is None else [(b"host", host.encode("latin-1"))]
    raw += [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers]
    data = body if isinstance(body, bytes) else (b"" if body is None else json.dumps(body).encode("utf-8"))
    named = {name for name, _ in raw}
    if auto and method == "POST":
        for name, value in ((b"origin", ORIGIN.encode()), (b"content-type", b"application/json"),
                            (b"content-length", str(len(data)).encode())):
            if name not in named:
                raw.append((name, value))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode("latin-1"), "query_string": query, "root_path": "",
             "headers": raw, "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", PORT)}
    pending = [{"type": "http.request", "body": part, "more_body": index < len(chunks) - 1}
               for index, part in enumerate(chunks)] if chunks is not None else \
        [{"type": "http.request", "body": data, "more_body": False}]
    sent = []

    async def receive():
        if pause:
            await asyncio.sleep(0)
        return pending.pop(0) if pending else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    await ui.app(scope, receive, send)
    start = sent[0]
    reply = Reply(start["status"], [(k.decode("latin-1"), v.decode("latin-1")) for k, v in start["headers"]],
                  b"".join(message.get("body", b"") for message in sent[1:]))
    names = [key for key, _ in reply.headers]
    assert not [key for key in names if key.startswith("access-control-")], reply.headers
    assert len(names) == len(set(names)), reply.headers
    assert {key: value for key, value in reply.headers if key in COMMON} == COMMON, reply.headers
    assert reply.values("content-length") == [str(len(reply.body))]
    ui.replies.append(reply)
    return reply


async def post(ui, path, body, **kwargs):
    return await request(ui, "POST", path, body=body, **kwargs)


async def open_session(ui):
    reply = await post(ui, f"/s/{NONCE}", {})
    assert reply.status == 200, reply.body
    [cookie] = reply.values("set-cookie")
    return cookie.split(";", 1)[0], reply.json()["key"]


def credentials(session, *, cookie=True, key=True):
    pair, tab_key = session
    return ([("cookie", pair)] if cookie else []) + ([("x-mos-ui-key", tab_key)] if key else [])


async def rpc(ui, session, method, params, *, ident=7, **kwargs):
    message = {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}
    return await post(ui, "/rpc", message, headers=credentials(session), **kwargs)


async def call(ui, session, name, arguments):
    return await rpc(ui, session, "tools/call", {"name": name, "arguments": arguments})


def refused(reply, code, *, ident=7):
    assert reply.status == 200, reply.body
    answer = reply.json()
    assert answer["id"] == ident and answer["error"]["code"] == types.INVALID_PARAMS, answer
    assert answer["error"]["data"] == {"code": code}, answer
    return answer


def error_of(reply):
    return reply.json()["error"]


# --------------------------------------------------------------------------------------- static GET, link, session
async def test_get_routes_serve_static_bytes_and_change_no_state(ui):
    host, dashboard = mcp_app.ui_bytes("admin_host.html"), mcp_app.ui_bytes("dashboard.html")
    for path, expected in (("/", host), (f"/s/{NONCE}", host), (f"/s/{OTHER_NONCE}", host),
                           ("/app/dashboard.html", dashboard)):
        reply = await request(ui, "GET", path)
        assert (reply.status, reply.body) == (200, expected), path
        assert reply.values("content-type") == ["text/html; charset=utf-8"] and not reply.values("set-cookie")
        assert NONCE.encode() not in reply.body
    assert (ui.state.link_state, ui.state.session, ui.lines) == ("open", None, [])      # nothing was spent
    assert (await post(ui, f"/s/{NONCE}", {})).status == 200


async def test_exchange_sets_one_strict_httponly_cookie_and_returns_the_tab_key_once(ui):
    reply = await post(ui, f"/s/{NONCE}", {})
    [header] = reply.values("set-cookie")
    match = re.fullmatch(rf"{COOKIE}=([A-Za-z0-9_-]{{43}}); HttpOnly; Path=/; SameSite=Strict", header)
    assert match, header
    body = reply.json()
    assert set(body) == {"ok", "key", "open_arguments", "idle_s"} and body["ok"] is True
    assert body["open_arguments"] == {"project": "proj"} and body["idle_s"] == 1800
    key, cookie = body["key"], match.group(1)
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", key) and key != cookie
    assert ui.lines == ["browser session opened (link spent; idle limit 30 min)."]
    session = (f"{COOKIE}={cookie}", key)
    later = [await call(ui, session, "memory_task_list", {"project": "p"}), await request(ui, "GET", "/"),
             await request(ui, "GET", "/app/dashboard.html"), await post(ui, f"/s/{NONCE}", {})]
    for other in later:
        text = repr(other.headers).encode() + other.body
        assert key.encode() not in text and cookie.encode() not in text
    assert vars(ui.state).get("session") and NONCE not in repr(vars(ui.state)) and key not in repr(vars(ui.state))


async def test_replayed_nonce_is_refused_410_and_reported_once(ui):
    session = await open_session(ui)
    for _ in range(3):
        reply = await post(ui, f"/s/{NONCE}", {})
        assert (reply.status, reply.json()) == (410, {"error": "link_spent"}) and not reply.values("set-cookie")
    assert ui.lines.count("refused another use of the one-time link. If it was not you, stop now (Ctrl+C).") == 1
    assert len(ui.lines) == 2 and not any(NONCE in line for line in ui.lines)
    assert (await call(ui, session, "memory_task_list", {"project": "p"})).status == 200   # the session is unchanged


async def test_two_concurrent_exchanges_yield_exactly_one_session(ui):
    replies = await asyncio.gather(post(ui, f"/s/{NONCE}", {}, pause=True), post(ui, f"/s/{NONCE}", {}, pause=True))
    assert sorted(reply.status for reply in replies) == [200, 410]


async def test_unknown_or_malformed_nonce_does_not_consume_the_link(ui):
    assert (await post(ui, f"/s/{OTHER_NONCE}", {})).status == 404
    for path in ("/s/short", f"/s/{NONCE}x", f"/s/{NONCE[:-1]}!", "/s/"):
        assert (await post(ui, path, {})).status == 404, path
    assert ui.state.link_state == "open" and ui.lines == []
    assert (await post(ui, f"/s/{NONCE}", {})).status == 200


async def test_refused_host_origin_or_request_never_consumes_the_link(ui):
    attempts = [dict(host=f"localhost:{PORT}"), dict(headers=[("origin", "http://evil.example")]),
                dict(headers=[("origin", f"http://localhost:{PORT}")]), dict(headers=[("origin", "null")]),
                dict(headers=[("content-type", "application/json")], auto=False),             # no Origin
                dict(headers=[("sec-fetch-site", "cross-site")]), dict(headers=[("content-type", "text/plain")]),
                dict(body=b'{"a": 1}'), dict(body=b"[]"), dict(query=b"x=1")]
    for attempt in attempts:
        options = {"body": {}, **attempt}
        reply = await post(ui, f"/s/{NONCE}", options.pop("body"), **options)
        assert reply.status in (400, 403, 415, 421), (attempt, reply.status)
        assert not reply.values("set-cookie")
    assert ui.state.link_state == "open" and ui.state.session is None
    assert (await post(ui, f"/s/{NONCE}", {})).status == 200          # DNS rebinding or a foreign page: nothing spent


async def test_expired_link_is_refused_and_stops_with_code_1(ui):
    ui.clock.now += admin_ui.NONCE_TTL_S + 1
    reply = await post(ui, f"/s/{NONCE}", {})
    assert (reply.status, reply.json()) == (410, {"error": "link_spent"})
    assert (ui.state.stop_reason, ui.state.exit_code, ui.state.link_state) == ("link_expired", 1, "expired")
    assert ui.lines == []                                              # not a second use: no alert
    clock, lines = Clock(), []
    state = admin_ui.UiState(PORT, NONCE, clock=clock, say=lines.append)
    assert state.due() is False                                         # not armed: the link is not printed yet
    state.arm()
    clock.now += admin_ui.NONCE_TTL_S
    assert state.due() is False
    clock.now += 0.5
    assert state.due() is True and (state.stop_reason, state.exit_code) == ("link_expired", 1)


async def test_state_requests_without_the_session_cookie_are_401_and_never_reach_the_gateway(ui):
    session = await open_session(ui)
    pair, key = session
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "memory_task_list", "arguments": {"project": "p"}}}
    for cookie in (None, f"{COOKIE}=wrong", f"{COOKIE}={'x' * 43}", f"{COOKIE}=wrong; {COOKIE}=other",
                   f"mos_ui_{PORT + 1}=" + pair.split("=", 1)[1], f"{COOKIE}=", "garbage"):
        headers = [("x-mos-ui-key", key)] + ([("cookie", cookie)] if cookie is not None else [])
        for path, body in (("/rpc", message), ("/bye", {})):
            reply = await post(ui, path, body, headers=headers)
            assert (reply.status, reply.json()) == (401, {"error": "session_required"}), (cookie, path)
    reply = await post(ui, "/rpc", message, headers=[("cookie", pair), ("cookie", pair), ("x-mos-ui-key", key)])
    assert (reply.status, reply.json()) == (400, {"error": "ambiguous_headers"})
    assert ui.gateway.calls == [] and ui.state.stop_reason is None
    reply = await post(ui, "/rpc", message, headers=[("cookie", f"other=1; {pair}; theme=dark"), ("x-mos-ui-key", key)])
    assert reply.status == 200 and ui.gateway.calls == [("memory_task_list", {"project": "p"})]


async def test_a_cookie_tossed_from_another_port_cannot_lock_the_session_out(ui):
    """Cookies are not isolated by port: a page of another port of 127.0.0.1 can add a value under the session
    cookie's name (a narrower Path is sent first). The session still accepts its own value, the tab key being the
    barrier; no matching value, or more than MAX_COOKIE_VALUES values, stays 401 (correction of the Lot 3 review)."""
    pair, key = await open_session(ui)
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "memory_task_list", "arguments": {"project": "p"}}}
    accepted = [f"{COOKIE}=tossed; {pair}", f"{pair}; {COOKIE}=tossed", f"{pair}; {pair}"]
    for cookie in accepted:
        reply = await post(ui, "/rpc", message, headers=[("cookie", cookie), ("x-mos-ui-key", key)])
        assert reply.status == 200, cookie
    tossed = [f"{COOKIE}=tossed{i}" for i in range(admin_ui.MAX_COOKIE_VALUES)]
    accepted.append("; ".join(tossed[1:] + [pair]))                     # exactly MAX_COOKIE_VALUES values
    reply = await post(ui, "/rpc", message, headers=[("cookie", accepted[-1]), ("x-mos-ui-key", key)])
    assert reply.status == 200
    for cookie, tab_key in (("; ".join(tossed), key), ("; ".join(tossed + [pair]), key),
                            (f"{COOKIE}=tossed; {pair}", "k" * 43)):
        reply = await post(ui, "/rpc", message, headers=[("cookie", cookie), ("x-mos-ui-key", tab_key)])
        assert (reply.status, reply.json()) == (401, {"error": "session_required"}), cookie
    assert ui.gateway.calls == [("memory_task_list", {"project": "p"})] * len(accepted)
    assert ui.state.stop_reason is None


def test_the_docs_say_that_on_windows_the_link_reaches_the_browser_command_line():
    """Correction of the Lot 3 review: ``os.startfile`` (ShellExecute) starts the default browser with the URL as an
    argument. The module, ``open_policy`` and OPERATIONS.md must say so (and that ``--no-open`` avoids it), never that
    the one-time link never goes on a command line."""
    from pathlib import Path
    operations = (Path(__file__).resolve().parents[2] / "v4" / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
    for name, text in (("module", admin_ui.__doc__), ("open_policy", admin_ui.open_policy.__doc__),
                       ("OPERATIONS.md", operations)):
        flat = " ".join(text.split())
        assert "never goes on a command line" not in flat, name
        assert "os.startfile" in flat and "the browser's command line" in flat, name
    assert "use `--no-open` and paste the link to avoid it" in " ".join(operations.split())


async def test_rpc_requires_the_tab_key_even_with_the_cookie(ui):
    session = await open_session(ui)
    for headers in (credentials(session, key=False), [("cookie", session[0]), ("x-mos-ui-key", "k" * 43)],
                    [("cookie", session[0]), ("x-mos-ui-key", session[0])], credentials(session, cookie=False)):
        reply = await post(ui, "/rpc", {"jsonrpc": "2.0", "id": 1, "method": "resources/read",
                                        "params": {"uri": mcp_app.DASHBOARD_URI}}, headers=headers)
        assert reply.status == 401, headers
    reply = await post(ui, "/rpc", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}},
                       headers=credentials(session) + [("x-mos-ui-key", session[1])])
    assert (reply.status, reply.json()) == (400, {"error": "ambiguous_headers"})
    assert (await rpc(ui, session, "resources/read", {"uri": mcp_app.DASHBOARD_URI})).status == 200


@pytest.mark.parametrize("host", [f"localhost:{PORT}", f"[::1]:{PORT}", f"127.0.0.1:{PORT + 1}", "evil.example",
                                  "127.0.0.1", f"127.0.0.1:{PORT}.evil.example", f"127.0.0.1:0{PORT}", None])
async def test_host_must_be_exactly_127_0_0_1_and_the_port(ui, host):
    for method, path in (("GET", "/"), ("GET", "/app/dashboard.html"), ("GET", f"/s/{NONCE}"), ("POST", "/rpc"),
                         ("POST", "/bye"), ("POST", f"/s/{NONCE}")):
        reply = await request(ui, method, path, body={} if method == "POST" else None, host=host)
        assert (reply.status, reply.json()) == (421, {"error": "host_refused"}), (method, path)
    reply = await request(ui, "GET", "/", headers=[("host", AUTHORITY)])                  # two Host headers
    assert (reply.status, reply.json()) == (400, {"error": "ambiguous_headers"})
    assert ui.state.link_state == "open" and ui.gateway.calls == []


async def test_origin_is_required_and_exact_on_every_post(ui):
    session = await open_session(ui)
    for origin in (None, "null", f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT + 1}",
                   f"https://127.0.0.1:{PORT}", f"{ORIGIN}/", "http://evil.example"):
        headers = credentials(session) + [("content-type", "application/json"), ("content-length", "2")]
        if origin is not None:
            headers.append(("origin", origin))
        for path in ("/rpc", "/bye"):
            reply = await post(ui, path, b"{}", headers=headers, auto=False)
            assert (reply.status, reply.json()) == (403, {"error": "origin_refused"}), (origin, path)
    for path in ("/", "/app/dashboard.html"):
        assert (await request(ui, "GET", path, headers=[("origin", "http://evil.example")])).status == 403
        assert (await request(ui, "GET", path, headers=[("origin", ORIGIN)])).status == 200
    assert ui.state.stop_reason is None and ui.gateway.calls == []


async def test_cross_site_fetch_metadata_is_refused(ui):
    for site in ("cross-site", "same-site", "none", "weird"):
        reply = await post(ui, f"/s/{NONCE}", {}, headers=[("sec-fetch-site", site)])
        assert (reply.status, reply.json()) == (403, {"error": "fetch_site_refused"}), site
    for site in ("cross-site", "same-site"):
        assert (await request(ui, "GET", "/", headers=[("sec-fetch-site", site)])).status == 403
    for site in ("none", "same-origin"):
        assert (await request(ui, "GET", f"/s/{NONCE}", headers=[("sec-fetch-site", site)])).status == 200
    assert (await post(ui, f"/s/{NONCE}", {}, headers=[("sec-fetch-site", "same-origin")])).status == 200


async def test_queries_encoded_paths_and_trailing_slashes_are_refused(ui):
    session = await open_session(ui)
    message = {"jsonrpc": "2.0", "id": 1, "method": "resources/read", "params": {"uri": mcp_app.DASHBOARD_URI}}
    reply = await post(ui, "/rpc", message, headers=credentials(session), query=b"x")
    assert (reply.status, reply.json()) == (400, {"error": "query_refused"})
    assert (await request(ui, "GET", "/app/dashboard.html", query=b"v=1")).status == 400
    for path in ("/%72pc", "/rpc/", "/app/../rpc", "//rpc", "/RPC", "/rpc%00", f"/s/{NONCE}/", "/app/",
                 "/app/admin_host.html", "/app/dashboard.html/", "/favicon.ico", "http://127.0.0.1/rpc", ""):
        method = "POST" if "rpc" in path.lower() else "GET"
        reply = await request(ui, method, path, body=message if method == "POST" else None,
                              headers=credentials(session) if method == "POST" else ())
        assert (reply.status, reply.json()) == (404, {"error": "not_found"}), path
    assert ui.gateway.calls == []


async def test_other_methods_are_405_and_no_response_has_cors_headers(ui):
    for method, path in (("OPTIONS", "/rpc"), ("HEAD", "/"), ("PUT", "/rpc"), ("DELETE", "/bye"), ("GET", "/rpc"),
                         ("GET", "/bye"), ("POST", "/"), ("POST", "/app/dashboard.html"), ("PATCH", f"/s/{NONCE}"),
                         ("OPTIONS", f"/s/{NONCE}")):
        reply = await request(ui, method, path, headers=[("access-control-request-method", "POST"),
                                                         ("origin", ORIGIN)], auto=False)
        assert (reply.status, reply.json()) == (405, {"error": "method_not_allowed"}), (method, path)
    assert ui.replies and ui.state.link_state == "open"          # (every reply was checked by ``request``)


async def test_content_type_and_body_size_are_enforced_before_parsing(ui):
    session = await open_session(ui)
    base = credentials(session) + [("origin", ORIGIN)]
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "memory_task_list", "arguments": {}}}).encode()
    for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x",
                 "application/jsonx", ""):
        reply = await post(ui, "/rpc", body, headers=base + [("content-type", kind),
                                                            ("content-length", str(len(body)))], auto=False)
        assert (reply.status, reply.json()) == (415, {"error": "content_type_refused"}), kind
    json_kind = [("content-type", "application/json")]
    reply = await post(ui, "/rpc", body, headers=base + json_kind, auto=False)
    assert (reply.status, reply.json()) == (411, {"error": "length_required"})
    for length in (str(admin_ui.MAX_BODY + 1), "abc", "-1", "1" * 12, "0x10"):
        reply = await post(ui, "/rpc", body, headers=base + json_kind + [("content-length", length)], auto=False)
        assert (reply.status, reply.json()) == (413, {"error": "body_too_large"}), length
    huge = [b"x" * (512 * 1024)] * 3                                    # a body beyond MAX_BODY, whatever is declared
    reply = await post(ui, "/rpc", b"", headers=base + json_kind + [("content-length", "10")], auto=False,
                       chunks=huge)
    assert (reply.status, reply.json()) == (400, {"error": "body_incomplete"})
    assert ui.gateway.calls == []
    reply = await post(ui, "/rpc", body, headers=credentials(session) + [("content-type",
                                                                          "application/json; charset=utf-8")])
    assert reply.status == 200 and ui.gateway.calls == [("memory_task_list", {})]


async def test_jsonrpc_envelope_is_strict(ui):
    session = await open_session(ui)
    cases = {
        b"{": types.PARSE_ERROR, b'{"jsonrpc":"2.0","jsonrpc":"2.0","id":1,"method":"tools/call","params":{}}':
            types.PARSE_ERROR, b'{"jsonrpc":"2.0","id":NaN,"method":"tools/call","params":{}}': types.PARSE_ERROR,
        b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"x","arguments":{"a":Infinity}}}':
            types.PARSE_ERROR, b"\xff\xfe": types.PARSE_ERROR, b"[" * 5000 + b"]" * 5000: types.PARSE_ERROR,
        b'{"jsonrpc":"2.0","id":true,"method":"tools/call","params":{}}': types.INVALID_REQUEST,
        b'{"jsonrpc":"1.0","id":1,"method":"tools/call","params":{}}': types.INVALID_REQUEST,
        b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{},"extra":1}': types.INVALID_REQUEST,
        b'{"jsonrpc":"2.0","method":"tools/call","params":{}}': types.INVALID_REQUEST,
        b'{"jsonrpc":"2.0","id":null,"method":"tools/call","params":{}}': types.INVALID_REQUEST,
        b'{"jsonrpc":"2.0","id":9007199254740992,"method":"tools/call","params":{}}': types.INVALID_REQUEST,
        b'{"jsonrpc":"2.0","id":"' + b"i" * 65 + b'","method":"tools/call","params":{}}': types.INVALID_REQUEST,
        b'{"jsonrpc":"2.0","id":"","method":"tools/call","params":{}}': types.INVALID_REQUEST,
        b'{"jsonrpc":"2.0","id":1.5,"method":"tools/call","params":{}}': types.INVALID_REQUEST,
        b'{"jsonrpc":"2.0","id":1,"method":7,"params":{}}': types.INVALID_REQUEST,
        b"[]": types.INVALID_REQUEST, b'"x"': types.INVALID_REQUEST,
    }
    for body, code in cases.items():
        reply = await post(ui, "/rpc", body, headers=credentials(session))
        answer = reply.json()
        assert reply.status == 200 and answer["id"] is None and answer["error"]["code"] == code, body[:80]
    reply = await post(ui, "/rpc", {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": []},
                       headers=credentials(session))
    refused(reply, "params_invalid", ident=3)
    assert ui.gateway.calls == []


def test_the_nesting_bound_of_a_body_is_explicit_and_the_same_on_every_python():
    # 4.4.1 (D2a): before, 5 000 levels were a parse error under 3.11 (RecursionError) and an invalid envelope under
    # 3.12 and 3.13. The bound itself is checked: one level under, at and over it, for arrays and objects.
    limit = admin_ui.MAX_BODY_DEPTH
    assert limit > admin_ui.MAX_DEPTH + 2                    # arguments too deep keep their own code (arguments_invalid)
    for opening, inner, closing in ((b"[", b"", b"]"), (b'{"a":', b"1", b"}")):
        for depth in (1, limit - 1, limit):
            assert admin_ui._strict_json(opening * depth + inner + closing * depth) is not None
        for depth in (limit + 1, 5000, 100_000):
            with pytest.raises(ValueError, match="^JSON nested too deeply$"):
                admin_ui._strict_json(opening * depth + inner + closing * depth)
    assert admin_ui._strict_json(b'"' + b"[{" * 5000 + b'"') == "[{" * 5000          # brackets of a string do not nest
    assert admin_ui._strict_json(b"[" + b",".join([b"[]"] * 5000) + b"]") == [[]] * 5000         # nor do siblings


async def test_arguments_too_deep_keep_their_code_up_to_the_bound_of_a_body(ui):
    # 4.4.1 (D2a, Codex r1): over HTTP, on every Python: accepted, then arguments_invalid with the id of the request,
    # then json_invalid beyond the bound of a body (the arguments are two levels under it).
    session, limit = await open_session(ui), admin_ui.MAX_BODY_DEPTH - 2

    async def send(depth):
        arguments = b'{"a":' * (depth - 1) + b"{}" + b"}" * (depth - 1)
        return await post(ui, "/rpc", b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"memory_search",'
                          b'"arguments":' + arguments + b"}}", headers=credentials(session))

    assert "result" in (await send(admin_ui.MAX_DEPTH)).json() and len(ui.gateway.calls) == 1
    for depth in (admin_ui.MAX_DEPTH + 1, 254, 255, 256, 257, limit - 1, limit):
        refused(await send(depth), "arguments_invalid", ident=1)
    for depth in (limit + 1, 5000, 100_000):
        answer = (await send(depth)).json()
        assert answer["id"] is None and answer["error"]["code"] == types.PARSE_ERROR, depth
        assert answer["error"]["data"] == {"code": "json_invalid"}, depth
    assert len(ui.gateway.calls) == 1


@pytest.mark.parametrize("method", ["tools/list", "resources/list", "resources/templates/list", "prompts/get",
                                    "sampling/createMessage", "ui/open-link", "ui/message", "ping", "initialize",
                                    "notifications/initialized", "completion/complete", "logging/setLevel"])
async def test_methods_outside_the_list_never_reach_the_gateway(ui, method):
    session = await open_session(ui)
    reply = await rpc(ui, session, method, {}, ident="abc")
    assert reply.json() == {"jsonrpc": "2.0", "id": "abc", "error": {
        "code": types.METHOD_NOT_FOUND, "message": "Method not found", "data": {"code": "method_not_allowed"}}}
    assert ui.gateway.calls == []


@pytest.mark.parametrize("name", sorted(admin_ui.FORBIDDEN_FOR_UI | (MUTATIONS - mcp_app.APP_MUTATIONS)
                                        | {"memory_unknown", "memory_dashboard_forget", "", "MEMORY_SEARCH"}))
async def test_tools_outside_the_allowlist_never_reach_the_gateway(ui, name):
    session = await open_session(ui)
    refused(await call(ui, session, name, {"project": "p", "request_id": "r", "facts": [{"text": "x"}]}),
            "tool_not_allowed")
    assert ui.gateway.calls == []


async def test_the_allowlist_is_exactly_the_app_tools(ui):
    session = await open_session(ui)
    for name in (123, None, ["memory_search"]):
        refused(await rpc(ui, session, "tools/call", {"name": name, "arguments": {}}), "tool_not_allowed")
    for params in ({"name": "memory_search", "arguments": {}, "_meta": {"progressToken": 1}},
                   {"name": "memory_search", "other": 1}):
        refused(await rpc(ui, session, "tools/call", params), "params_invalid")
    for arguments in ([], "x", 1):
        refused(await call(ui, session, "memory_search", arguments), "arguments_invalid")
    deep = {}
    for _ in range(admin_ui.MAX_DEPTH):
        deep = {"a": deep}
    refused(await call(ui, session, "memory_search", deep), "arguments_invalid")
    refused(await call(ui, session, "memory_search", {"query": "x" * admin_ui.MAX_ARGS}), "arguments_too_large")
    assert ui.gateway.calls == []
    reads = sorted(mcp_app.APP_TOOLS - mcp_app.APP_MUTATIONS)
    for name in reads:
        arguments = {"project": "p", "client_provenance": {"client_id": "page"}, "anything": [1, {"b": None}]}
        reply = await call(ui, session, name, arguments)
        assert reply.json()["result"] == ui.gateway.result
    assert ui.gateway.calls == [(name, {"project": "p", "client_provenance": {"client_id": "page"},
                                        "anything": [1, {"b": None}]}) for name in reads]       # reads: as given
    assert (await rpc(ui, session, "tools/call", {"name": "memory_open_dashboard"})).status == 200
    assert ui.gateway.calls[-1] == ("memory_open_dashboard", {})


async def test_task_update_carries_only_the_app_patch_keys(ui):
    session = await open_session(ui)
    good = {"project": "p", "task_id": "t", "expected_etag": "e", "request_id": "ui-1", "reason": "dashboard",
            "patch": {key: "v" for key in sorted(mcp_app.APP_PATCH_KEYS)}, "evidence": [{"type": "item", "ref": "i"}]}
    assert (await call(ui, session, "memory_task_update", good)).status == 200
    assert ui.gateway.calls == [("memory_task_update", good)]
    for patch_key in ("title", "owner", "context_id", "Status"):
        refused(await call(ui, session, "memory_task_update", {**good, "patch": {"status": "open", patch_key: "x"}}),
                "patch_key_refused")
    for patch in (None, {}, [], "done"):
        arguments = {**good, "patch": patch} if patch is not None else {k: v for k, v in good.items() if k != "patch"}
        refused(await call(ui, session, "memory_task_update", arguments), "patch_invalid")
    for extra in ("title", "owner", "mode", "confirm"):
        refused(await call(ui, session, "memory_task_update", {**good, extra: "x"}), "argument_not_allowed")
    for request_id in (None, "", "r" * 201, 5, ["r"]):
        arguments = {**good, "request_id": request_id} if request_id is not None else \
            {k: v for k, v in good.items() if k != "request_id"}
        refused(await call(ui, session, "memory_task_update", arguments), "request_id_required")
    refused(await call(ui, session, "memory_task_update", {**good, "query": "q"}), "query_refused")
    assert len(ui.gateway.calls) == 1


async def test_forget_needs_one_item_its_revision_and_a_request_id_never_a_query(ui):
    session = await open_session(ui)
    good = {"project": "p", "item_id": "i", "expected_revision": REVISION, "request_id": "ui-2",
            "reason": "dashboard: forget"}
    assert (await call(ui, session, "memory_forget", good)).status == 200
    assert ui.gateway.calls == [("memory_forget", good)]                    # the page's request_id, exactly
    without = {k: v for k, v in good.items() if k != "expected_revision"}
    refused(await call(ui, session, "memory_forget", without), "expected_revision_required")
    for revision in ("A" * 64, "a" * 63, "a" * 65, None, 1, ""):
        refused(await call(ui, session, "memory_forget", {**good, "expected_revision": revision}),
                "expected_revision_required")
    refused(await call(ui, session, "memory_forget", {**good, "query": "q", "confirm": True}), "query_refused")
    refused(await call(ui, session, "memory_forget", {**without, "query": "q"}), "query_refused")
    for item_id in ("", None, 3):
        refused(await call(ui, session, "memory_forget", {**good, "item_id": item_id}), "item_id_required")
    refused(await call(ui, session, "memory_forget", {k: v for k, v in good.items() if k != "item_id"}),
            "item_id_required")
    refused(await call(ui, session, "memory_forget", {k: v for k, v in good.items() if k != "request_id"}),
            "request_id_required")
    for extra in ("confirm", "ids", "mode"):
        refused(await call(ui, session, "memory_forget", {**good, extra: True}), "argument_not_allowed")
    assert len(ui.gateway.calls) == 1


async def test_resources_read_serves_only_the_pinned_dashboard_and_locally(ui):
    session = await open_session(ui)
    answer = (await rpc(ui, session, "resources/read", {"uri": mcp_app.DASHBOARD_URI}, ident=0)).json()
    [content] = answer["result"]["contents"]
    assert answer["id"] == 0 and content == {"uri": mcp_app.DASHBOARD_URI, "mimeType": mcp_app.UI_MIME,
                                             "text": mcp_app.dashboard_html()}
    assert hashlib.sha256(content["text"].encode("utf-8")).hexdigest() == mcp_app.UI_FILES["dashboard.html"]
    for uri in ("ui://memory-os/admin_host.html", f"ui://memory-os/{MARKER}.html", "file:///etc/passwd",
                mcp_app.DASHBOARD_URI + "?x", mcp_app.DASHBOARD_URI.upper(), None, 1):
        reply = await rpc(ui, session, "resources/read", {"uri": uri})
        refused(reply, "resource_not_allowed")
        assert MARKER.encode() not in reply.body
    refused(await rpc(ui, session, "resources/read", {"uri": mcp_app.DASHBOARD_URI, "_meta": {}}), "params_invalid")
    assert ui.gateway.calls == []                                            # never an upstream read


async def test_idle_and_absolute_limits_end_the_session_with_code_0(ui):
    session = await open_session(ui)
    ui.clock.now += admin_ui.IDLE_S - 1
    assert (await call(ui, session, "memory_task_list", {})).status == 200          # activity refreshes the session
    ui.clock.now += admin_ui.IDLE_S + 1
    assert (await call(ui, session, "memory_task_list", {})).status == 401
    assert (ui.state.stop_reason, ui.state.exit_code) == ("idle", 0)
    assert (await post(ui, f"/s/{NONCE}", {})).status == 410                        # no second session, ever
    aged = Ui(**{**vars(ui), "clock": Clock(), "lines": [], "replies": []})
    aged.state = admin_ui.UiState(PORT, NONCE, clock=aged.clock, say=aged.lines.append)
    aged.app = admin_ui.AdminUiApp(aged.state, admin_ui.Pages.load(), aged.gateway)
    aged.state.arm()
    session = await open_session(aged)
    steps = 0
    while (await call(aged, session, "memory_task_list", {})).status == 200:
        aged.clock.now += admin_ui.IDLE_S - 60
        steps += 1
    assert steps == admin_ui.MAX_AGE_S // (admin_ui.IDLE_S - 60) + 1
    assert (aged.state.stop_reason, aged.state.exit_code) == ("max_age", 0)


async def test_bye_ends_the_session_clears_the_cookie_and_stops(ui):
    session = await open_session(ui)
    reply = await post(ui, "/bye", {"x": 1}, headers=credentials(session))
    assert (reply.status, reply.json()) == (400, {"error": "body_invalid"}) and ui.state.stop_reason is None
    reply = await post(ui, "/bye", {}, headers=credentials(session))
    assert (reply.status, reply.json()) == (200, {"ok": True})
    assert reply.values("set-cookie") == [f"{COOKIE}=; Max-Age=0; HttpOnly; Path=/; SameSite=Strict"]
    assert (ui.state.stop_reason, ui.state.exit_code) == ("closed_by_browser", 0)
    assert (await call(ui, session, "memory_task_list", {})).status == 401
    assert (await post(ui, "/bye", {}, headers=credentials(session))).status == 401
    assert (await post(ui, f"/s/{NONCE}", {})).status == 410 and ui.gateway.calls == []


def page_hashes(html: bytes) -> tuple:
    """The sha256 CSP sources of the one inline script and the one style, recomputed from the shipped bytes."""
    text = html.decode("utf-8")
    [script] = re.findall(r"<script>(.*?)</script>", text, re.S)
    [style] = re.findall(r"<style>(.*?)</style>", text, re.S)
    return tuple("'sha256-" + base64.b64encode(hashlib.sha256(part.encode("utf-8")).digest()).decode() + "'"
                 for part in (script, style))


async def test_security_headers_and_exact_csp_on_every_response(ui):
    host = await request(ui, "GET", "/")
    script, style = page_hashes(mcp_app.ui_bytes("admin_host.html"))
    assert dict(host.headers)["content-security-policy"] == (
        f"default-src 'none'; connect-src 'self'; frame-src 'self'; script-src {script}; style-src {style}; "
        "base-uri 'none'; form-action 'none'; require-trusted-types-for 'script'; trusted-types 'none'; "
        "frame-ancestors 'none'")
    assert dict(host.headers)["x-frame-options"] == "DENY"
    assert dict(host.headers)["cross-origin-opener-policy"] == "same-origin"
    dashboard = await request(ui, "GET", "/app/dashboard.html")
    script, style = page_hashes(mcp_app.ui_bytes("dashboard.html"))
    assert dict(dashboard.headers)["content-security-policy"] == (
        f"default-src 'none'; connect-src 'none'; script-src {script}; style-src {style}; base-uri 'none'; "
        "form-action 'none'; require-trusted-types-for 'script'; trusted-types 'none'; frame-ancestors 'self'; "
        "sandbox allow-scripts")
    assert dict(dashboard.headers)["x-frame-options"] == "SAMEORIGIN"
    session = await open_session(ui)
    await call(ui, session, "memory_task_list", {})
    await request(ui, "GET", "/nowhere")
    for reply in ui.replies:
        headers = dict(reply.headers)
        assert "unsafe" not in headers["content-security-policy"] and "server" not in headers
        if reply not in (host, dashboard):
            assert headers["content-type"] == "application/json" and headers["x-frame-options"] == "DENY"
            assert headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'; sandbox"


def test_pages_fail_closed_on_anything_but_the_pinned_bytes(monkeypatch):
    host = mcp_app.ui_bytes("admin_host.html")
    assert admin_ui.page_csp(host).startswith("default-src 'none'; connect-src 'self'")
    meta = re.search(rb'<meta http-equiv="Content-Security-Policy" content="[^"]*">', host).group(0)
    for altered in (host.replace(meta, b""), host.replace(meta, meta + meta),
                    host.replace(meta, meta.replace(b"script-src", b"script-src 'unsafe-inline'")),
                    host.replace(meta, meta.replace(b"base-uri", b"frame-ancestors *; base-uri")),
                    host.replace(meta, meta.replace(b"default-src 'none'; ", b"")),
                    host.replace(meta, meta.replace(b"default-src", b"sandbox; default-src"))):
        with pytest.raises(admin_ui.UiRefused) as caught:
            admin_ui.page_csp(altered)
        assert caught.value.code == "ui_resource_invalid"

    def unavailable(name):
        raise mcp_app.DashboardUnavailable("UI file integrity")

    monkeypatch.setattr(mcp_app, "ui_bytes", unavailable)
    with pytest.raises(admin_ui.UiRefused) as caught:
        admin_ui.Pages.load()
    assert caught.value.code == "ui_resource_invalid"


async def test_websocket_and_unexpected_errors_fail_closed(ui, caplog):
    sent = []

    async def send(message):
        sent.append(message)

    await ui.app({"type": "websocket", "headers": [(b"host", AUTHORITY.encode())], "path": "/rpc"}, None, send)
    assert sent == [{"type": "websocket.close", "code": 1008}]
    await ui.app({"type": "lifespan"}, None, send)
    assert len(sent) == 1
    session = await open_session(ui)
    ui.gateway.error = KeyError(MARKER)
    with caplog.at_level(logging.ERROR, logger="memory_os_v4.ops.admin_ui"):
        reply = await call(ui, session, "memory_search", {"query": MARKER})
    assert (reply.status, reply.json()) == (500, {"error": "internal_error"})
    assert MARKER not in caplog.text and "request failed" in caplog.text
    assert session[1] not in caplog.text and NONCE not in caplog.text


# --------------------------------------------------------------------------------------------------- the gateway
class FakeRelay:
    def __init__(self, last_error=None):
        self.last_error = last_error


class FakeCatalog:
    def __init__(self, provenance=True):
        self.provenance = provenance

    def mutation_client_supported(self, name):
        return self.provenance


class FakeDurable:
    def __init__(self, outcome):
        self.outcome, self.calls = outcome, []

    async def call(self, name, arguments):
        self.calls.append((name, arguments))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


async def test_gateway_sets_the_admin_provenance_and_passes_results_through():
    result = types.CallToolResult(content=[types.TextContent(type="text", text='{"ok": true}')],
                                  structuredContent={"ok": True, "forgotten": ["i"]})
    forged = {"item_id": "i", "expected_revision": REVISION, "request_id": "r", "reason": "x",
              "client_provenance": {"client_id": "forged-by-the-page", "client_version": "0"}}
    durable = FakeDurable(result)
    answer = await admin_ui.Gateway(FakeRelay(), durable, FakeCatalog(True)).call_tool("memory_forget", forged)
    assert answer == {"content": [{"type": "text", "text": '{"ok": true}'}],
                      "structuredContent": {"ok": True, "forgotten": ["i"]}, "isError": False}
    [(name, sent)] = durable.calls
    assert sent["client_provenance"] == {"client_id": "memory-os-admin-ui", "client_version": __version__}
    assert {k: v for k, v in sent.items() if k != "client_provenance"} == \
        {k: v for k, v in forged.items() if k != "client_provenance"}
    durable = FakeDurable(result)
    await admin_ui.Gateway(FakeRelay(), durable, FakeCatalog(False)).call_tool("memory_forget", forged)
    assert "client_provenance" not in durable.calls[0][1]                 # a schema without it: never sent
    durable = FakeDurable(result)
    await admin_ui.Gateway(FakeRelay(), durable, FakeCatalog(True)).call_tool("memory_search", {"query": "q"})
    assert durable.calls == [("memory_search", {"query": "q"})]          # reads unchanged


async def test_secret_guard_refusal_passes_through_as_not_sent():
    details = {"ok": False, "code": "secret_detected", "request_id": "r", "attempt_outcome": "not_sent",
               "mutation_sent": False, "automatic_retry": False, "findings": [{"field": "reason"}]}
    durable = FakeDurable(PreflightRefusal(details))
    answer = await admin_ui.Gateway(FakeRelay(), durable, FakeCatalog()).call_tool(
        "memory_task_update", {"request_id": "r", "patch": {"status": "done"}})
    assert answer == {"content": [{"type": "text", "text": json.dumps(details, ensure_ascii=False)}],
                      "structuredContent": details, "isError": True}
    assert len(durable.calls) == 1


async def test_uncertain_outcome_is_an_error_without_retry_and_foreign_text_never_shows():
    message = ("memory-os: request_id=ui-9; code=outcome_uncertain; outcome uncertain or refused. Use "
               "memory_request_status; do not repeat the mutation.")
    durable = FakeDurable(RuntimeError(message))
    gateway = admin_ui.Gateway(FakeRelay({"code": "upstream_unavailable"}), durable, FakeCatalog())
    with pytest.raises(admin_ui.RpcFailure) as caught:
        await gateway.call_tool("memory_forget", {"item_id": "i", "request_id": "ui-9"})
    assert caught.value.code == -32000 and len(durable.calls) == 1
    assert caught.value.data == {"code": "outcome_uncertain", "uncertain": True, "automatic_retry": False,
                                 "request_id": "ui-9"}
    for relay_error, exc, mutation, code in (
            ({"code": "control_timeout"}, ValueError(MARKER), True, "control_timeout"),
            (None, OSError(MARKER), True, "relay_error"),
            ({"code": "upstream_unavailable"}, RuntimeError(MARKER), False, "upstream_unavailable"),
            (None, RuntimeError(MARKER + "; code=evil_code;"), False, "relay_error")):
        durable = FakeDurable(exc)
        name, arguments = ("memory_forget", {"request_id": "r"}) if mutation else ("memory_search", {"query": "q"})
        with pytest.raises(admin_ui.RpcFailure) as caught:
            await admin_ui.Gateway(FakeRelay(relay_error), durable, FakeCatalog()).call_tool(name, arguments)
        failure = caught.value
        assert MARKER not in failure.message and MARKER not in json.dumps(failure.data)
        assert failure.data["code"] == code and failure.data["uncertain"] is mutation
        assert failure.data["automatic_retry"] is False and len(durable.calls) == 1


async def test_an_upstream_failure_reaches_the_page_as_a_jsonrpc_error(ui):
    session = await open_session(ui)
    ui.gateway.error = admin_ui.RpcFailure(-32000, admin_ui.MUTATION_FAILED, {
        "code": "outcome_uncertain", "uncertain": True, "automatic_retry": False, "request_id": "ui-3"})
    reply = await call(ui, session, "memory_forget", {"item_id": "i", "expected_revision": REVISION,
                                                      "request_id": "ui-3"})
    assert reply.json() == {"jsonrpc": "2.0", "id": 7, "error": {"code": -32000, "message": admin_ui.MUTATION_FAILED,
                                                                 "data": ui.gateway.error.data}}
    assert len(ui.gateway.calls) == 1


# ------------------------------------------------------------------------------------- contract and upstream
def init_result(name="memory-os-v4", version=__version__):
    return types.InitializeResult(protocolVersion="2025-06-18", capabilities=types.ServerCapabilities(),
                                  serverInfo=types.Implementation(name=name, version=version))


def test_ui_contract_is_consistent_with_the_relay(monkeypatch):
    admin_ui.check_contract()
    assert mcp_app.APP_MUTATIONS <= MUTATIONS and (mcp_app.APP_TOOLS - mcp_app.APP_MUTATIONS) <= READS
    assert not mcp_app.APP_TOOLS & admin_ui.FORBIDDEN_FOR_UI and mcp_app.OPEN_DASHBOARD not in MUTATIONS
    assert set(admin_ui.MUTATION_KEYS) == mcp_app.APP_MUTATIONS
    for name, value in (("APP_TOOLS", mcp_app.APP_TOOLS | {"memory_add_facts"}),
                        ("APP_TOOLS", mcp_app.APP_TOOLS | {"memory_not_a_read"}),
                        ("APP_MUTATIONS", mcp_app.APP_MUTATIONS | {"memory_search"})):
        with monkeypatch.context() as patched:
            patched.setattr(mcp_app, name, frozenset(value))
            with pytest.raises(admin_ui.UiRefused) as caught:
                admin_ui.check_contract()
            assert caught.value.code == "ui_contract_inconsistent"


def test_upstream_identity_version_and_catalog_checks():
    admin_ui.check_identity(init_result())
    admin_ui.check_catalog(init_result(), mcp_app.APP_TOOLS | {"memory_request_status"})
    cases = ((init_result(name="other-server"), None, "upstream_not_memory_os"),
             (init_result(version="4.3.0"), None, "upstream_version_mismatch"),
             (init_result(version=f"9.9\n{MARKER}"), None, "upstream_version_mismatch"),
             (init_result(), mcp_app.APP_TOOLS - {"memory_list_items"}, "upstream_without_ui"),
             (init_result(), {"memory_request_status"}, "upstream_without_ui"))
    for init, names, code in cases:
        with pytest.raises(admin_ui.UiRefused) as caught:
            admin_ui.check_identity(init) if names is None else admin_ui.check_catalog(init, names)
        assert caught.value.code == code and MARKER not in caught.value.message
    with pytest.raises(admin_ui.UiRefused) as caught:
        admin_ui.check_identity(init_result(version="4.3.0"))
    assert "4.3.0" in caught.value.message and __version__ in caught.value.message


def settings(tmp_path) -> OpsSettings:
    return OpsSettings(url="http://127.0.0.1:9/mcp/", token_file=tmp_path / "token", store_dir=tmp_path / "store",
                       backup_dir=tmp_path / "backups", backup_key=tmp_path / "key", ops_dir=tmp_path / "ops",
                       service_label=None)


class FakeSession:
    def __init__(self, tools):
        self.tools = tools

    async def list_tools(self):
        return types.ListToolsResult(tools=[types.Tool(name=name, inputSchema={"type": "object"})
                                            for name in sorted(self.tools)])


def fake_owner(init, tools, contacts):
    """An upstream owner that answers ``initialize`` with ``init`` (or fails with it) and lists ``tools``."""
    async def run_owner(settings, requests, ready, **_):  # 4.4.0 Lot 5: start_upstream passes state=
        contacts.append(settings.url)
        ready(init)
        if isinstance(init, BaseException):
            return
        async with requests:
            async for request in requests:
                value = await request.op(FakeSession(tools))
                async with request.reply:
                    await request.reply.send(value)
    return run_owner


def no_bind():
    raise AssertionError("nothing may be bound after a refusal")


async def test_refusals_before_bind_never_print_a_link(tmp_path, monkeypatch):
    from memory_os_v4.ops.auth import SecretFileError

    monkeypatch.setattr(admin_ui, "bind_loopback", no_bind)
    args = SimpleNamespace(no_open=True, project=None)
    cases = ((SecretFileError("token_missing: nothing sent"), mcp_app.APP_TOOLS, "token_missing"),
             (ConnectionRefusedError(MARKER), mcp_app.APP_TOOLS, "upstream_unavailable"),
             (init_result(name="other"), mcp_app.APP_TOOLS, "upstream_not_memory_os"),
             (init_result(version="4.3.1-other"), mcp_app.APP_TOOLS, "upstream_version_mismatch"),
             (init_result(), mcp_app.APP_TOOLS - {"memory_open_dashboard"}, "upstream_without_ui"),
             (init_result(), set(), "upstream_without_ui"))
    for init, tools, code in cases:
        contacts, out = [], []
        monkeypatch.setattr(admin_ui, "owner", fake_owner(init, tools, contacts))
        stream = SimpleNamespace(write=out.append, flush=lambda: None)
        with pytest.raises(admin_ui.UiRefused) as caught:
            await admin_ui.run(args, settings(tmp_path), out=stream, environ={}, platform="linux")
        assert caught.value.code == code and contacts == ["http://127.0.0.1:9/mcp/"] and out == []
        assert MARKER not in caught.value.message
    assert not list(tmp_path.iterdir())                                      # no journal, no file at all


async def test_refused_in_a_container_or_on_bad_local_files_before_any_upstream_contact(tmp_path, monkeypatch):
    contacts = []
    monkeypatch.setattr(admin_ui, "owner", fake_owner(init_result(), mcp_app.APP_TOOLS, contacts))
    monkeypatch.setattr(admin_ui, "bind_loopback", no_bind)
    args = SimpleNamespace(no_open=True, project=None)
    with monkeypatch.context() as patched:
        patched.setattr(admin_ui.http_security, "in_container", lambda exists=None: True)
        with pytest.raises(admin_ui.UiRefused) as caught:
            await admin_ui.run(args, settings(tmp_path))
        assert caught.value.code == "ui_in_container"
    with monkeypatch.context() as patched:
        patched.setattr(mcp_app, "APP_TOOLS", mcp_app.APP_TOOLS | {"memory_add_facts"})
        with pytest.raises(admin_ui.UiRefused) as caught:
            await admin_ui.run(args, settings(tmp_path))
        assert caught.value.code == "ui_contract_inconsistent"
    with monkeypatch.context() as patched:
        patched.setattr(admin_ui, "page_csp", lambda html: (_ for _ in ()).throw(
            admin_ui.UiRefused("ui_resource_invalid", admin_ui.RESOURCE_INVALID)))
        with pytest.raises(admin_ui.UiRefused) as caught:
            await admin_ui.run(args, settings(tmp_path))
        assert caught.value.code == "ui_resource_invalid"
    assert contacts == []


# ----------------------------------------------------------------------------- browser, command line, listener
def test_browser_open_policy_and_the_link_never_on_a_command_line():
    assert admin_ui.open_policy(True, "darwin", {})[0] is None
    assert admin_ui.open_policy(False, "darwin", {})[0] == "osascript"
    assert admin_ui.open_policy(False, "win32", {})[0] == "windows"
    for platform, environ in (("linux", {}), ("freebsd", {}), ("darwin", {"BROWSER": "firefox"}),
                              ("win32", {"BROWSER": "x"}), ("linux", {"BROWSER": "x"})):
        kind, line = admin_ui.open_policy(False, platform, environ)
        assert kind is None and "paste" in line, (platform, environ)
    assert "process list" in admin_ui.open_policy(False, "linux", {})[1]
    url = f"http://127.0.0.1:{PORT}/s/{NONCE}"
    runs, started = [], []

    def run(argv, **kwargs):
        runs.append((argv, kwargs))
        return SimpleNamespace(returncode=0)

    assert admin_ui.open_url("osascript", url, run=run) is True
    [(argv, kwargs)] = runs
    assert argv == ["/usr/bin/osascript"] and not any(NONCE in part for part in argv)
    assert kwargs["input"] == f'open location "{url}"'.encode() and kwargs["check"] is False
    assert admin_ui.open_url("windows", url, startfile=started.append) is True and started == [url]
    for bad in (url + '"', url.replace("127.0.0.1", "localhost"), url + "/x", f"https://127.0.0.1:{PORT}/s/{NONCE}"):
        assert admin_ui.open_url("osascript", bad, run=run) is False
    assert admin_ui.open_url(None, url, run=run) is False and len(runs) == 1 and started == [url]
    assert admin_ui.open_url("osascript", url, run=lambda argv, **kw: SimpleNamespace(returncode=1)) is False


def test_cli_has_no_host_or_port_option_and_prints_refusals_as_json(monkeypatch, capsys):
    monkeypatch.setenv("MEMORY_V4_URL", "http://127.0.0.1:9/mcp/")
    started = []
    monkeypatch.setattr(admin_ui, "main", lambda args, s: started.append(args) or 0)
    for argv in (["ui", "--host", "0.0.0.0"], ["ui", "--port", "80"], ["ui", "--bind", "0.0.0.0"],
                 ["ui", "--no"], ["ui", "--project", ""], ["ui", "--project", "a\nb"],
                 ["ui", "--project", "x" * 513], ["ui", "127.0.0.1"]):
        with pytest.raises(SystemExit) as caught:
            cli.main(argv)
        assert caught.value.code == 2, argv
    assert started == [] and "http://" not in capsys.readouterr().out
    assert cli.main(["ui", "--no-open", "--project", "p-1"]) == 0
    assert (started[0].no_open, started[0].project) == (True, "p-1")
    assert cli.main(["ui"]) == 0 and (started[1].no_open, started[1].project) == (False, None)
    capsys.readouterr()
    monkeypatch.setattr(admin_ui, "main", lambda args, s: (_ for _ in ()).throw(
        admin_ui.UiRefused("upstream_without_ui", "fixed text")))
    assert cli.main(["ui", "--no-open"]) == 1
    assert json.loads(capsys.readouterr().out) == {"ok": False, "code": "upstream_without_ui", "error": "fixed text"}
    monkeypatch.setattr(admin_ui, "main", lambda args, s: (_ for _ in ()).throw(RuntimeError(MARKER)))
    assert cli.main(["ui", "--no-open"]) == 1
    printed = capsys.readouterr().out
    assert json.loads(printed)["code"] == "ui_failed" and MARKER not in printed


def test_bind_loopback_listens_on_127_0_0_1_only():
    sock = admin_ui.bind_loopback()
    try:
        host, port = sock.getsockname()[:2]
        assert host == "127.0.0.1" and port not in (0, 8765) and sock.family == socket.AF_INET
        assert sock.get_inheritable() is False
        with socket.create_connection(("127.0.0.1", port), timeout=5):
            pass
    finally:
        sock.close()


def test_windows_the_listener_is_exclusive():
    sock = admin_ui.bind_loopback()
    try:
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE) == 1
        other = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with pytest.raises(OSError):
                other.bind(sock.getsockname()[:2])
        finally:
            other.close()
    finally:
        sock.close()


def test_posix_the_listener_sets_no_reuse_option():
    sock = admin_ui.bind_loopback()
    try:
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR) == 0
        if hasattr(socket, "SO_REUSEPORT"):
            assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT) == 0
    finally:
        sock.close()


def test_the_relay_journal_label_is_additive(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_V4_RELAY_JOURNAL_DIR", str(tmp_path / "relay"))
    monkeypatch.setenv("MEMORY_V4_CLIENT_ID", "stdio-client")
    labelled = DurableRelay(None, settings(tmp_path), client_label=admin_ui.JOURNAL_LABEL)
    plain = DurableRelay(None, settings(tmp_path))
    try:
        assert labelled.ledger().path.name.startswith("admin-ui-") and labelled.label() == "admin-ui"
        assert plain.ledger().path.name.startswith("stdio-client-") and plain.label() == "stdio-client"
    finally:
        labelled.close()
        plain.close()
    monkeypatch.delenv("MEMORY_V4_CLIENT_ID")
    assert DurableRelay(None, settings(tmp_path)).label() == "unknown"


# The branch of the other system is not collected (a skip would block P1/TZ on the cells): see the module docstring.
for _other in [name for name in globals() if name.startswith("test_posix_" if WINDOWS else "test_windows_")]:
    globals().pop(_other)
globals().pop("_other", None)
