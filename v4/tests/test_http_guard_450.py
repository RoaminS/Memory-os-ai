"""4.5.0, Lot 4: the bounds of the HTTP guard (``http_security.Limits``): body, rate, concurrency, wrong tokens, headers.

Three levels. The guard alone, with raw ASGI scopes, a fake application and an injected clock: what is refused, in which
order, and that a refusal never reaches the application. The REAL server of ``test_startup_450`` (uvicorn, the SDK, the
engine) with raw bytes on a socket: what a client that lies can obtain. The REAL relay in front of it: a 413 or a 429 is
never an uncertain mutation. The sizes and rates themselves are measured by ``bench/load_450.py``."""
from __future__ import annotations

import asyncio
import json
import re
import socket
import sys
import time
import tracemalloc
import types

import anyio
import pytest

from memory_os_v4 import http_protocol, http_security, server
from memory_os_v4.http_security import LIMITS, Limits, LocalHTTPGuard, local_security_settings
from memory_os_v4.ops import relay
from memory_os_v4.ops.auth import read_token
from memory_os_v4.ops.settings import OpsSettings
import test_startup_450 as startup450
from test_startup_450 import WAIT_S, lexical, serving, settings_of

environment = startup450.environment        # the fixture: the throwaway environment of a real server

TOKEN = b"synthetic-test-token-" + b"z" * 32
PORT = 18765
AUTH = [("host", f"127.0.0.1:{PORT}"), ("authorization", "Bearer " + TOKEN.decode())]
JSON = [("content-type", "application/json"), ("accept", "application/json, text/event-stream")]


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class App:
    """Reads the whole body, then answers; ``gate``: held there until it is set."""

    def __init__(self):
        self.served, self.bodies, self.gate, self.entered = 0, [], None, 0

    async def __call__(self, scope, receive, send):
        self.entered += 1
        body = b""
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            body += message["body"]
            if not message.get("more_body"):
                break
        if self.gate is not None:
            await self.gate.wait()
        self.served += 1
        self.bodies.append(body)
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"cache-control", b"no-cache, no-transform"), (b"content-type", b"text/event-stream")]})
        await send({"type": "http.response.body", "body": b"served"})


def guard(**limits):
    """The guard, its application, its clock; ``made.slept``: what it waited, in seconds of that clock (nothing is slept)."""
    app, clock, slept = App(), Clock(), []

    async def sleep(seconds):
        slept.append(round(seconds, 6))
        clock.now += seconds
        await asyncio.sleep(0)
    made = LocalHTTPGuard(app, settings=local_security_settings("127.0.0.1", PORT), token=TOKEN,
                          limits=Limits(**limits), clock=clock, sleep=sleep)
    made.slept = slept
    return made, app, clock


async def ask(made, *, method="POST", path="/mcp/", headers=(), auth=AUTH, fragments=(b"",), receive=None, client=50000):
    """(status, {header: [values]}, body, how many fragments were read)."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(k.encode(), v.encode()) for k, v in (*auth, *(JSON if method == "POST" else ()), *headers)],
             "client": ("127.0.0.1", client), "server": ("127.0.0.1", PORT)}
    waiting, read, sent = list(fragments), [], []

    async def arriving():
        read.append(1)
        return {"type": "http.request", "body": waiting.pop(0), "more_body": bool(waiting)}

    async def send(message):
        sent.append(message)
    await made(scope, receive or arriving, send)
    if not sent:
        return None, {}, b"", len(read)
    out: dict = {}
    for key, value in sent[0]["headers"]:
        out.setdefault(key.decode().lower(), []).append(value.decode())
    return sent[0]["status"], out, b"".join(m.get("body", b"") for m in sent[1:]), len(read)


# =================================================================================== the body
def test_a_declared_body_beyond_the_limit_is_refused_before_a_byte_is_read():
    made, app, _ = guard(body_bytes=100)
    status, headers, body, read = asyncio.run(ask(made, headers=[("content-length", "101")], fragments=[b"x" * 101]))
    assert (status, json.loads(body)) == (413, {"error": "payload_too_large", "outcome": "not_started"})
    assert read == 0 and app.entered == 0 and "connection" not in headers       # kept: the client reads its answer
    for length, close in (("800", None), ("801", ["close"])):
        assert asyncio.run(ask(made, headers=[("content-length", length)]))[1].get("connection") == close
    assert asyncio.run(ask(made, headers=[("content-length", "100")], fragments=[b"x" * 60, b"x" * 40]))[0] == 200
    assert app.bodies == [b"x" * 100]


@pytest.mark.parametrize("size", [1, 7, 64])
def test_the_bytes_received_are_counted_whatever_the_fragments(size):
    made, app, _ = guard(body_bytes=100)
    whole, left = divmod(100, size)
    exact = [b"x" * size] * whole + ([b"x" * left] if left else [])
    assert asyncio.run(ask(made, headers=[("transfer-encoding", "chunked")], fragments=exact))[0] == 200
    beyond = [b"x" * size] * 1000
    status, headers, body, read = asyncio.run(ask(made, headers=[("transfer-encoding", "chunked")], fragments=beyond))
    assert (status, json.loads(body)["error"]) == (413, "payload_too_large")
    assert read == 100 // size + 1 and app.served == 1 and headers["connection"] == ["close"]
    assert made._serving == {"call": 0, "stream": 0}


def test_one_gib_in_fragments_costs_less_than_16_mib_through_the_real_application(environment, monkeypatch):
    """The application of the server, SDK included (it gathers the body), in Python's own allocations; the resident
    memory of a real process is measured by ``bench/load_450.py``."""
    lexical(monkeypatch)
    made = server._build_http_app("127.0.0.1", PORT)
    token = read_token(OpsSettings.from_env().token_file)
    fragment, read = b" " * 65536, []

    async def endless():
        read.append(1)
        assert len(read) <= 2 ** 30 // 65536
        return {"type": "http.request", "body": bytes(fragment), "more_body": True}

    async def main():
        async with made.app.router.lifespan_context(made.app):
            tracemalloc.start()
            try:
                answer = await ask(made, auth=[AUTH[0], ("authorization", f"Bearer {token}")],
                                   headers=[("transfer-encoding", "chunked")], receive=endless)
                return answer, tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
    (status, _, body, _), peak = asyncio.run(main())
    assert status == 413 and json.loads(body)["outcome"] == "not_started"
    assert len(read) == LIMITS.body_bytes // 65536 + 1
    assert LIMITS.body_bytes <= peak < 16 * 2 ** 20            # the lower bound: the body really went through the SDK


def test_the_sdk_never_applies_a_smaller_limit_than_the_guard(environment, monkeypatch):
    from mcp.server import streamable_http_manager
    seen, real = [], streamable_http_manager.StreamableHTTPSessionManager

    def manager(**arguments):
        seen.append(arguments["max_request_body_size"])
        return real(**arguments)
    monkeypatch.setattr(streamable_http_manager, "StreamableHTTPSessionManager", manager)
    assert server._build_http_app("127.0.0.1", PORT).limits.body_bytes == seen[0] == LIMITS.body_bytes == 8 * 2 ** 20


def test_a_body_that_does_not_end_is_refused_and_gives_its_place_back():
    made, app, _ = guard(body_timeout_s=0.05)

    async def stalled():
        await asyncio.Event().wait()
    status, headers, body, _ = asyncio.run(ask(made, headers=[("content-length", "10")], receive=stalled))
    assert (status, json.loads(body)["error"], app.served) == (408, "request_timeout", 0)
    assert headers["connection"] == ["close"] and made._serving["call"] == 0


def test_a_slow_drip_does_not_restart_the_bound_and_the_wait_for_the_end_of_the_client_has_none():
    made, app, clock = guard(body_timeout_s=10)
    dripped = []

    async def drip():
        clock.now += 4
        dripped.append(1)
        assert len(dripped) < 10
        return {"type": "http.request", "body": b"x", "more_body": True}
    assert asyncio.run(ask(made, receive=drip))[0] == 408 and app.served == 0 and len(dripped) == 3

    async def then_nothing():           # a first byte just before the bound, then silence: only what is left is waited for
        if len(dripped) == 4:
            await asyncio.Event().wait()
        dripped.append(1)
        clock.now += 9.95
        return {"type": "http.request", "body": b"x", "more_body": True}
    assert asyncio.run(asyncio.wait_for(ask(made, receive=then_nothing), 5))[0] == 408

    async def after(scope, receive, send):
        await receive()
        clock.now += 1000               # the body is whole: the next message is the disconnection, however late
        assert (await receive())["type"] == "http.disconnect"
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body"})
    made.app = after
    messages = [{"type": "http.request", "body": b"x", "more_body": False}, {"type": "http.disconnect"}]

    async def receive():
        if len(messages) == 1:          # the client leaves a little later: a tool call may last longer than any body
            await asyncio.sleep(0.05)
        return messages.pop(0)
    assert asyncio.run(ask(made, receive=receive))[0] == 204


@pytest.mark.parametrize("headers", [
    [("content-length", "-1")], [("content-length", "+5")], [("content-length", "5 ")], [("content-length", "")],
    [("content-length", "5, 5")], [("content-length", "0x5")], [("content-length", "9" * 19)],
    [("content-length", "5"), ("content-length", "5")], [("Content-Length", "5"), ("content-length", "6")],
    [("content-length", "5"), ("transfer-encoding", "chunked")],
    [("transfer-encoding", "chunked"), ("transfer-encoding", "chunked")],
    [("transfer-encoding", "gzip, chunked")], [("transfer-encoding", "identity")]])
def test_contradictory_or_invalid_framing_is_refused_before_everything(headers):
    made, app, _ = guard()
    for auth in (AUTH, AUTH[:1]):                       # even before the credentials
        status, answered, _, read = asyncio.run(ask(made, auth=auth, headers=headers, fragments=[b"hello"]))
        assert (status, read, app.entered) == (400, 0, 0), headers
        assert answered["connection"] == ["close"]


@pytest.mark.parametrize("declared,fragments", [("10", [b"12345"]), ("4", [b"12345"]), ("4", [b"123", b"45", b"6"])])
def test_a_length_that_lies_is_refused_when_the_body_shows_it(declared, fragments):
    made, app, _ = guard()
    status, _, body, read = asyncio.run(ask(made, headers=[("content-length", declared)], fragments=fragments))
    assert (status, app.served, json.loads(body)["outcome"]) == (400, 0, "not_started")
    assert read == min(len(fragments), 2)               # refused as soon as the body shows it, not at its end


def test_a_client_that_leaves_in_the_middle_gives_its_place_back():
    made, app, _ = guard(in_flight=1)
    messages = [{"type": "http.request", "body": b"{", "more_body": True}, {"type": "http.disconnect"}]

    async def receive():
        assert made._serving["call"] == 1
        return messages.pop(0)
    for _ in range(3):
        messages[:] = [{"type": "http.request", "body": b"{", "more_body": True}, {"type": "http.disconnect"}]
        assert asyncio.run(ask(made, receive=receive))[0] is None and made._serving["call"] == 0
    assert app.served == 0 and asyncio.run(ask(made))[0] == 200


# =================================================================================== rate and concurrency
def test_the_limits_of_the_product_are_these():
    assert LIMITS == Limits(
        body_bytes=8 * 2 ** 20, bodies_bytes=128 * 2 ** 20, body_timeout_s=120, rate_per_s=200, burst=1000, connection_per_s=100,
        connection_burst=200, wait_s=1, waiting=256, in_flight=64, streams=128, strangers_per_s=20, strangers_burst=50, strangers=1024,
        stranger_s=5, stranger_share=4, accept_batch=64, fragments=16384)
    assert http_security.UNLIMITED_PATHS == {"/health", "/ready"}


def test_a_request_beyond_the_rate_waits_for_its_turn_then_is_refused_when_the_turn_is_too_far():
    made, app, clock = guard(rate_per_s=2, burst=3, connection_per_s=1000, connection_burst=1000)

    async def main():
        assert [(await ask(made))[0] for _ in range(6)] == [200] * 6        # three at once, then one every half second
        assert made.slept == [0.5, 0.5, 0.5]
        made.slept.clear()
        made._sleep = held = Held()
        waiting = [asyncio.create_task(ask(made, client=n)) for n in range(5)]
        await held.until(5)
        # two turns are within a second; the others are answered 429, after that same second, body read
        assert sorted(held.asked) == [0.5, 1, 1, 1, 1]
        held.release()
        answers = [await each for each in waiting]
        assert [status for status, *_ in answers] == [200, 200, 429, 429, 429]
        status, headers, body, _ = answers[-1]
        assert json.loads(body) == {"error": "rate_limited", "outcome": "not_started"} and int(headers["retry-after"][0]) >= 1
        assert headers["memory-os-expected-store-contract"] == ["sha256-v1"] and "connection" not in headers
        for path in ("/health", "/ready"):
            assert [(await ask(made, method="GET", path=path))[0] for _ in range(20)] == [200] * 20
        clock.now += 3600                               # never more than the reserve
        made._sleep = held = Held()
        waiting = [asyncio.create_task(ask(made)) for _ in range(4)]
        await held.until(1)
        assert held.asked == [0.5]
        held.release()
        assert [(await each)[0] for each in waiting] == [200] * 4
    asyncio.run(asyncio.wait_for(main(), WAIT_S))
    assert app.served == 6 + 2 + 40 + 4


class Held:
    """A ``sleep`` that ends when the test says so; ``asked``: the durations."""

    def __init__(self):
        self.asked, self.over = [], asyncio.Event()

    async def __call__(self, seconds):
        self.asked.append(round(seconds, 6))
        await self.over.wait()

    async def until(self, count):
        while len(self.asked) < count:
            await asyncio.sleep(0)

    def release(self):
        self.over.set()


@pytest.mark.parametrize("path", ["/health/", "/healthz", "/ready/x", "//health", "/metrics", "/other"])
def test_only_the_two_exact_health_routes_are_never_limited(path):
    made, _, _ = guard(rate_per_s=0.001, burst=1)
    assert asyncio.run(ask(made, method="GET", path=path))[0] == 200
    assert made._serving == {"call": 0, "stream": 0}
    assert asyncio.run(ask(made, method="GET", path=path))[0] == 429


def test_one_connection_in_a_loop_is_held_below_the_whole_budget_and_the_others_do_not_wait():
    made, _, clock = guard()

    async def main():
        start = clock.now
        for _ in range(LIMITS.connection_burst + 1000):
            assert (await ask(made, client=1))[0] == 200
        assert 1000 / (clock.now - start) == pytest.approx(LIMITS.connection_per_s)
        made.slept.clear()
        for other in range(2, 12):
            assert (await ask(made, client=other))[0] == 200
        assert made.slept == []
    asyncio.run(main())
    assert LIMITS.connection_per_s <= LIMITS.rate_per_s / 2


@pytest.mark.parametrize("soft,allowed", [(None, 1024), (64, 16), (256, 64), (1024, 256), (10 ** 6, 1024), (8, 8)])
def test_strangers_get_a_quarter_of_the_descriptors_within_bounds(soft, allowed):
    assert http_security.stranger_budget(LIMITS, soft) == allowed


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: the descriptors of a process are limited by setrlimit")
def test_the_soft_limit_of_descriptors_is_raised_towards_the_hard_one_and_sets_the_budget(monkeypatch):
    import resource
    calls, state = [], {"limit": (256, 4096)}

    def setrlimit(kind, value):
        calls.append(value)
        if value[0] > 2048:
            raise ValueError("refused by the system")
        state["limit"] = value
    monkeypatch.setattr(resource, "getrlimit", lambda kind: state["limit"])
    monkeypatch.setattr(resource, "setrlimit", setrlimit)
    monkeypatch.setitem(http_security.BUDGET, "strangers", 0)
    assert http_protocol.prepare() == 2048 and calls == [(4096, 4096), (2048, 4096)]
    assert http_security.BUDGET["strangers"] == 512
    calls.clear()
    assert http_protocol.prepare() == 2048 and calls == [(4096, 4096)]         # nothing above: kept


def test_the_line_for_a_place_is_served_in_the_order_of_arrival():
    made, app, _ = guard(in_flight=1, wait_s=30)
    order = []

    async def main():
        app.gate = asyncio.Event()
        first = asyncio.create_task(ask(made, client=1))
        while app.entered < 1:
            await asyncio.sleep(0)
        waiting = []
        for port in (10, 11, 12):
            waiting.append(asyncio.create_task(ask(made, client=port)))
            while len(made._line) < len(waiting):
                await asyncio.sleep(0)
        real = made.app

        async def noted(scope, receive, send):
            order.append(scope["client"][1])
            await real(scope, receive, send)
        made.app = noted
        app.gate.set()
        await first
        for each in waiting:
            await each
    asyncio.run(asyncio.wait_for(main(), WAIT_S))
    assert order == [10, 11, 12]


def test_the_paces_of_old_connections_are_forgotten():
    made, _, _ = guard(rate_per_s=10 ** 6, burst=10 ** 6)

    async def main():
        for port in range(http_security.CONNECTIONS_KEPT + 50):
            await ask(made, client=port)
    asyncio.run(main())
    assert len(made._own) == http_security.CONNECTIONS_KEPT and ("127.0.0.1", 0) not in made._own


def test_a_429_is_sent_after_a_wait_of_which_the_number_is_bounded():
    made, _, _ = guard(rate_per_s=0.001, burst=0, waiting=2)

    async def main():
        made._sleep = held = Held()
        waiting = [asyncio.create_task(ask(made, client=n)) for n in range(2)]
        await held.until(2)
        status, headers, _, _ = await ask(made, client=9)           # no room to wait: at once, and closed
        assert (status, headers["connection"], held.asked) == (429, ["close"], [1, 1])
        held.release()
        answers = [await each for each in waiting]
        assert all("connection" not in headers for _, headers, _, _ in answers) and made._held == 0
    asyncio.run(asyncio.wait_for(main(), WAIT_S))


@pytest.mark.parametrize("headers,fragments,read,closed", [
    ([("content-length", "6")], [b"abc", b"def"], 2, False), ([], [b""], 0, False),
    ([("content-length", str(2 ** 20 + 1))], [b"x"], 0, True), ([("transfer-encoding", "chunked")], [b"x"], 0, True)])
def test_the_body_of_a_429_is_read_when_it_is_short_else_the_connection_is_closed(headers, fragments, read, closed):
    """A client that still sends would lose the answer (and a relay, the proof that its mutation was not executed)."""
    made, app, _ = guard(rate_per_s=0.001, burst=0)
    status, answered, _, seen = asyncio.run(ask(made, headers=headers, fragments=fragments))
    assert (status, seen, app.entered, "connection" in answered) == (429, read, 0, closed)


def test_places_are_given_in_order_and_a_wait_that_is_too_long_or_cancelled_gives_nothing_away():
    made, app, _ = guard(in_flight=2, streams=1, waiting=3, wait_s=30)

    async def main():
        app.gate = asyncio.Event()
        calls = [asyncio.create_task(ask(made, client=n)) for n in range(2)]
        stream = asyncio.create_task(ask(made, method="GET"))
        while app.entered < 3:
            await asyncio.sleep(0)
        assert made._serving == {"call": 2, "stream": 1}
        assert (await ask(made, method="GET"))[0] == 429            # a stream does not end: nothing to wait for
        waiting = [asyncio.create_task(ask(made, client=n)) for n in range(10, 13)]
        while len(made._line) < 3:
            await asyncio.sleep(0)
        assert (await ask(made, client=13))[0] == 429 and app.entered == 3          # the line is full
        waiting[0].cancel()                                         # it was the first in the line
        with pytest.raises(asyncio.CancelledError):
            await waiting[0]
        assert len(made._line) == 2
        calls[0].cancel()                                           # its place goes to the next one, at once
        with pytest.raises(asyncio.CancelledError):
            await calls[0]
        while app.entered < 4:
            await asyncio.sleep(0)
        assert made._serving == {"call": 2, "stream": 1} and len(made._line) == 1
        app.gate.set()
        assert [(await each)[0] for each in (calls[1], *waiting[1:], stream)] == [200] * 4
        assert made._serving == {"call": 0, "stream": 0} and not made._line
        made.limits = Limits(in_flight=0, wait_s=0.02)
        assert (await ask(made))[0] == 429 and not made._line
    asyncio.run(asyncio.wait_for(main(), WAIT_S))


def test_all_the_bodies_together_are_bounded_and_what_is_over_is_given_back():
    made, app, _ = guard(bodies_bytes=100)

    async def main():
        app.gate = asyncio.Event()
        first = asyncio.create_task(ask(made, fragments=[b"x" * 70]))
        while not made._bodies:
            await asyncio.sleep(0)
        status, headers, _, _ = await ask(made, fragments=[b"x" * 20, b"x" * 20])
        assert (status, headers["retry-after"], headers["connection"], made._bodies) == (429, ["1"], ["close"], 70)
        app.gate.set()
        assert (await first)[0] == 200 and made._bodies == 0
        assert (await ask(made, fragments=[b"x" * 100]))[0] == 200
    asyncio.run(asyncio.wait_for(main(), WAIT_S))


def test_the_bodies_read_before_a_429_are_given_back_and_a_normal_call_passes_after_many():
    """Codex, Lot 4 r1: the body read before a 429 was added to the total of the bodies and never given back; enough 429
    filled ``bodies_bytes`` and every call with a body was refused for good. Given back on every path: read whole, the
    client gone in the middle, the request cancelled while it is read."""
    made, app, _ = guard(in_flight=0, wait_s=0.001, bodies_bytes=100)
    for n in range(40):                                     # 240 bytes read in all: beyond 100 if one stayed counted
        status, headers, _, read = asyncio.run(ask(made, headers=[("content-length", "6")], fragments=[b"abc", b"def"],
                                                   client=n))
        assert (status, read, "connection" in headers, made._bodies) == (429, 2, False, 0), n

    async def gone():
        yield {"type": "http.request", "body": b"abc", "more_body": True}
        yield {"type": "http.disconnect"}
    messages = gone()
    assert asyncio.run(ask(made, headers=[("content-length", "6")], receive=messages.__anext__))[0] == 429
    assert made._bodies == 0

    async def cancelled():
        never = asyncio.Event()

        async def arriving():
            if made._bodies:
                await never.wait()
            return {"type": "http.request", "body": b"abc", "more_body": True}
        task = asyncio.create_task(ask(made, headers=[("content-length", "6")], receive=arriving))
        while not made._bodies:
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(asyncio.wait_for(cancelled(), WAIT_S))
    assert made._bodies == 0 and app.entered == 0
    made.limits = Limits(bodies_bytes=100)
    assert asyncio.run(ask(made, headers=[("content-length", "100")], fragments=[b"x" * 100]))[0] == 200
    assert app.bodies == [b"x" * 100] and made._bodies == 0 and made._serving == {"call": 0, "stream": 0}


def test_a_place_handed_over_to_a_request_cancelled_at_that_instant_is_given_back():
    """The other counter of the guard taken before its ``finally``: ``_leave`` hands the place to the first that waits; if
    that one is cancelled before it runs again, the place was kept for good."""
    made, app, _ = guard(in_flight=1, waiting=4, wait_s=30)

    async def main():
        app.gate = asyncio.Event()
        holder = asyncio.create_task(ask(made, client=1))
        while app.entered < 1:
            await asyncio.sleep(0)
        waiter = asyncio.create_task(ask(made, client=2))
        while not made._line:
            await asyncio.sleep(0)
        holder.cancel()                                     # its place goes to the waiter...
        waiter.cancel()                                     # ...which is cancelled before it can take it
        for task in (holder, waiter):
            with pytest.raises(asyncio.CancelledError):
                await task
        assert made._serving == {"call": 0, "stream": 0} and not made._line
        app.gate.set()
        assert (await ask(made, client=3))[0] == 200
        assert made._serving == {"call": 0, "stream": 0}
    asyncio.run(asyncio.wait_for(main(), WAIT_S))


PATHS = {        # the limits, the request, its fragments, its answer when nothing interrupts it
    "served": ({}, {}, [b"abc", b"def", b"ghi"], 200),
    "stream": ({}, {"method": "GET"}, [b""], 200),
    "no turn yet": ({"burst": 0, "rate_per_s": 2.0}, {}, [b"abc", b"def"], 200),
    "no turn": ({"burst": 0, "rate_per_s": 0.01}, {"headers": [("content-length", "6")]}, [b"abc", b"def"], 429),
    "no place": ({"in_flight": 0, "waiting": 0}, {"headers": [("content-length", "6")]}, [b"abc", b"def"], 429),
    "no stream": ({"streams": 0}, {"method": "GET"}, [b""], 429),
    "too large": ({"body_bytes": 5}, {}, [b"abc", b"def"], 413),
    "a length that lies": ({}, {"headers": [("content-length", "4")]}, [b"abc", b"def"], 400),
    "no room for the body": ({"bodies_bytes": 5}, {}, [b"abc", b"def"], 429),
    "a stranger": ({"strangers_burst": 0}, {"auth": AUTH[:1]}, [b""], 401),
}


@pytest.mark.parametrize("end", ["cancelled", "gone", "failed"])
@pytest.mark.parametrize("name", PATHS)
def test_no_counter_is_kept_wherever_a_request_ends(name, end):
    """Every path of the guard, interrupted at each of its steps in turn: the task cancelled, the client gone, the
    connection broken under the reading. All the counters are at zero after each one, and a normal call is served."""
    limits, request, fragments, status = PATHS[name]

    async def main(at: int) -> bool:
        """True when the request was over before the step ``at``."""
        made, app, _ = guard(**limits)
        steps = 0

        async def receive():
            nonlocal steps
            await asyncio.sleep(0)
            steps += 1
            if end != "cancelled" and steps > at:
                if end == "failed":
                    raise ConnectionResetError
                return {"type": "http.disconnect"}
            piece = waiting.pop(0) if waiting else None
            return {"type": "http.disconnect"} if piece is None else {"type": "http.request", "body": piece,
                                                                      "more_body": bool(waiting)}
        waiting = list(fragments)
        task = asyncio.create_task(ask(made, receive=receive, **request))
        if end == "cancelled":
            for _ in range(at):
                await asyncio.sleep(0)
            over = task.done()
            task.cancel()
        [answer] = await asyncio.gather(task, return_exceptions=True)
        if end != "cancelled":
            over = steps <= at
        assert (made._serving, made._bodies, made._held, made._slowed, len(made._line)) == (
            {"call": 0, "stream": 0}, 0, 0, 0, 0), at
        if over:
            assert answer[0] == status, (at, answer)
        made.limits = Limits()
        made._rate, made._own = http_security._Pace(200.0, 1000, made._clock), type(made._own)()
        assert (await ask(made, fragments=[b"x" * 6]))[0] == 200, at
        assert made._serving == {"call": 0, "stream": 0} and made._bodies == 0
        return over
    ends = [asyncio.run(asyncio.wait_for(main(at), WAIT_S)) for at in range(40)]
    assert ends[-1] is True and (ends[0] is False or not fragments[0])      # interrupted from its first step to its last


def test_a_place_is_never_lost_whenever_the_one_that_waits_for_it_is_cancelled():
    """The same for the line: the place is handed over while requests that wait are cancelled, at each step in turn."""
    async def main(at: int) -> None:
        made, app, _ = guard(in_flight=1, waiting=4, wait_s=30)
        app.gate = asyncio.Event()
        holder = asyncio.create_task(ask(made, client=1))
        while app.entered < 1:
            await asyncio.sleep(0)
        waiters = [asyncio.create_task(ask(made, client=n)) for n in (2, 3, 4)]
        while len(made._line) < 3:
            await asyncio.sleep(0)
        app.gate.set()
        for _ in range(at):
            await asyncio.sleep(0)
        for waiter in waiters[:2]:
            waiter.cancel()
        assert (await holder)[0] == 200 and (await waiters[2])[0] == 200, at    # the last one always gets its turn
        await asyncio.gather(*waiters[:2], return_exceptions=True)
        assert made._serving == {"call": 0, "stream": 0} and not made._line and made._bodies == 0, at
    for at in range(20):
        asyncio.run(asyncio.wait_for(main(at), WAIT_S))


def test_the_guard_names_the_owner_for_the_request_with_the_token_and_for_nothing_after_it():
    from contextvars import copy_context
    from memory_os_v4 import authorization
    assert authorization.principal.get() is None        # nobody by default in a test, as in a real process
    made, app, _ = guard()
    seen, served = [], app.__call__

    async def seeing(scope, receive, send):
        seen.append(authorization.principal.get())
        await served(scope, receive, send)
    made.app = seeing

    async def main():
        authorization.principal.set(None)
        assert (await ask(made, auth=AUTH[:1]))[0] == 401 and seen == []
        assert (await ask(made))[0] == 200 and seen == [authorization.LOCAL_OWNER]
        assert authorization.principal.get() is None

        async def failing(scope, receive, send):
            raise RuntimeError("synthetic")
        made.app = failing
        with pytest.raises(RuntimeError):
            await ask(made)
        assert authorization.principal.get() is None
    copy_context().run(asyncio.run, main())


@pytest.mark.parametrize("coding,status", [("gzip", 415), ("br", 415), ("identity, gzip", 415), ("Identity", 200)])
def test_a_compressed_body_is_refused_not_failed(coding, status):
    made, app, _ = guard()
    got, headers, body, read = asyncio.run(ask(made, headers=[("content-encoding", coding)], fragments=[b"x"]))
    assert got == status and (status == 200 or (read, app.entered, json.loads(body)["outcome"]) == (0, 0, "not_started"))


def test_a_refusal_never_starts_a_second_answer():
    made, _, _ = guard(body_bytes=10)
    sent = []

    async def hasty(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        while True:
            await receive()
    made.app = hasty

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request", "body": b"x" * 6, "more_body": True}
    scope = {"type": "http", "method": "POST", "path": "/mcp/", "scheme": "http", "query_string": b"", "client": None,
             "server": ("127.0.0.1", PORT), "headers": [(k.encode(), v.encode()) for k, v in (*AUTH, *JSON)]}
    asyncio.run(made(scope, receive, send))
    assert [message["status"] for message in sent] == [200] and made._serving["call"] == 0


def test_ten_clients_at_work_never_wait():
    """With the limits of the product and the costs measured on real relays (``bench/load_450.py``, calibrate): 5 requests to
    start, 2 per call. Ten clients that start together, then one call per second each, for ten minutes."""
    made, _, clock = guard()

    async def main():
        for client in range(10):
            for _ in range(5):
                assert (await ask(made, client=client))[0] == 200
        for _ in range(600):
            for client in range(10):
                assert (await ask(made, client=client))[0] == 200 == (await ask(made, client=client))[0]
            clock.now += 1
    asyncio.run(main())
    assert made.slept == [] and LIMITS.in_flight >= 6 * 10


def test_a_failure_of_the_application_gives_the_place_back():
    made, _, _ = guard(in_flight=1)

    async def broken(scope, receive, send):
        raise RuntimeError("synthetic")
    made.app = broken
    for _ in range(3):
        with pytest.raises(RuntimeError):
            asyncio.run(ask(made))
    assert made._serving["call"] == 0


def test_callers_without_the_token_are_told_so_slower_and_slower_and_nobody_else_is():
    made, app, clock = guard(strangers_per_s=1, strangers_burst=3)
    wrong = [AUTH[0], ("authorization", "Bearer " + "w" * 53)]

    async def main():
        made._sleep = held = Held()
        answers = [asyncio.create_task(ask(made, auth=auth, client=n)) for n, auth in enumerate((wrong, AUTH[:1], wrong, wrong, wrong))]
        await held.until(2)
        assert held.asked == [1, 1]                     # the fourth: its turn in a second; the fifth: too far, the same wait
        made.slept.clear()
        assert (await ask(made))[0] == 200              # the right token never waits for them
        assert len(held.asked) == 2
        held.release()
        for each in answers:                            # never a 429: an old token must be told that it is refused
            status, headers, body, read = await each
            assert (status, headers["www-authenticate"], headers["connection"], read) == (401, ["Bearer"], ["close"], 0)
            assert TOKEN not in body
    asyncio.run(asyncio.wait_for(main(), WAIT_S))
    assert app.served == 1


def test_every_answer_forbids_storing_and_sniffing_once():
    made, _, _ = guard(burst=2, body_bytes=10, rate_per_s=0.001)
    expected = ["memory-os-expected-store", "not-a-digest"]

    async def main():
        seen = {}
        for arguments in ({}, {"headers": [tuple(expected)]}, {}, {"auth": AUTH[:1]}, {"auth": AUTH[1:]},
                          {"headers": [("content-length", "11")]}, {"headers": [("content-length", "x")]},
                          {"headers": [("origin", "http://attacker.invalid")]}, {"headers": [("host", "twice")]}):
            status, headers, _, _ = await ask(made, **arguments)
            seen.setdefault(status, []).append(headers)
        return seen
    seen = asyncio.run(main())
    assert sorted(seen) == [200, 400, 401, 403, 413, 421, 429]
    for status, answers in seen.items():
        for headers in answers:
            assert headers["x-content-type-options"] == ["nosniff"], status
            assert headers["cache-control"] == ["no-store, no-transform" if status == 200 else "no-store"], status


def test_the_notice_of_a_refusal_is_written_at_most_once_a_minute(caplog):
    made, _, clock = guard(rate_per_s=0.0001, burst=1, wait_s=0)

    async def main():
        for _ in range(500):
            await ask(made)
        clock.now += 61
        await ask(made)
    asyncio.run(main())
    said = [r.getMessage() for r in caplog.records if r.name == "memory_os_v4.http_security"]
    assert said == ["HTTP requests refused or slowed by the guard: 1 since the last notice (now: rate)",
                    "HTTP requests refused or slowed by the guard: 499 since the last notice (now: rate)"]


# =================================================================================== the real server, raw bytes
def block(running) -> str:
    [text] = running.call("memory_block_get", {"name": "n", "project": "p"})["blocks"].values()
    return text


def raw(running, head: bytes, body: bytes = b"", *, half_close=False) -> bytes:
    """What the server answers to these exact bytes (``half_close``: the client says that it will send no more)."""
    token = running.client.headers["Authorization"].encode()
    with socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S) as sock:
        sock.sendall(b"POST /mcp/ HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: %s\r\nContent-Type: application/json\r\n"
                     b"Accept: application/json, text/event-stream\r\nConnection: close\r\n%s\r\n" % (running.port, token, head)
                     + body)
        if half_close:
            sock.shutdown(socket.SHUT_WR)
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    return data


def test_the_real_server_refuses_what_lies_and_serves_one_byte_fragments(environment, monkeypatch):
    lexical(monkeypatch)
    call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "memory_block_set", "arguments": {
        "name": "n", "text": "written", "project": "p"}}}).encode()
    with serving() as running:
        running.until("ready", status=200)
        for head, body in ((b"Content-Length: -1\r\n", b""), (b"Content-Length: 5\r\nContent-Length: 6\r\n", b"hello"),
                           (b"Content-Length: %d\r\nTransfer-Encoding: chunked\r\n" % len(call), b"0\r\n\r\n"),
                           (b"Content-Length: 12abc\r\n", b"")):
            assert raw(running, head, body).startswith(b"HTTP/1.1 400"), head
        # shorter than said, then gone: nothing is executed (and nothing to answer to)
        raw(running, b"Content-Length: %d\r\n" % (len(call) + 1), call, half_close=True)
        # longer than said: what is cut is no JSON
        assert raw(running, b"Content-Length: 40\r\n", call[:40]).startswith(b"HTTP/1.1 400")
        assert block(running) == ""
        pieces = b"".join(b"1\r\n%c\r\n" % byte for byte in call) + b"0\r\n\r\n"
        answer = raw(running, b"Transfer-Encoding: chunked\r\n", pieces)
        assert answer.startswith(b"HTTP/1.1 200") and answer.lower().count(b"cache-control:") == 1
        assert block(running) == "written"


def test_the_real_server_gives_every_counter_back_and_runs_nothing_whatever_its_clients_do(environment, monkeypatch):
    """Clients that break their connection, at the head, in the body, during the call, or that send what the SDK refuses."""
    import struct
    lexical(monkeypatch)
    call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "memory_block_set", "arguments": {
        "name": "n", "text": "written", "project": "p"}}}).encode()
    status = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "memory_status", "arguments": {}}}).encode()

    def broken(running, method: bytes, head: bytes, body: bytes) -> None:
        token = running.client.headers["Authorization"].encode()
        with socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0))   # a reset
            sock.sendall(method + b" /mcp/ HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: %s\r\nContent-Type: application/json\r\n"
                         b"Accept: application/json, text/event-stream\r\n%s\r\n" % (running.port, token, head) + body)
    with serving() as running:
        running.until("ready", status=200)
        made, chunked = guard_of(running), b"Transfer-Encoding: chunked\r\n"
        for _ in range(5):
            for method, head, body in ((b"POST", b"Content-Length: %d\r\n" % len(call), call[:-1]), (b"POST", chunked, b"5\r\nhel"),
                                       (b"POST", chunked, b"%x\r\n%s\r\n" % (len(call), call)), (b"POST", chunked, b"zz\r\n"),
                                       (b"POST", b"Content-Length: %d\r\n" % len(status), status), (b"GET", b"", b"")):
                broken(running, method, head, body)
        for body in (b"{", b"[]", b'"text"', b'{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": 5}}',
                     b'{"jsonrpc": "2.0", "id": 1, "method": "tasks/list"}', b'{"jsonrpc": "2.0", "method": "notifications/none"}'):
            assert raw(running, b"Content-Length: %d\r\n" % len(body), body).startswith((b"HTTP/1.1 200", b"HTTP/1.1 202", b"HTTP/1.1 400"))
        deadline = time.monotonic() + WAIT_S
        while (made._serving != {"call": 0, "stream": 0} or made._bodies) and time.monotonic() < deadline:
            time.sleep(0.005)
        assert (made._serving, made._bodies, made._held, made._slowed, len(made._line)) == ({"call": 0, "stream": 0}, 0, 0, 0, 0)
        assert block(running) == ""                     # no body was whole: nothing ran


def test_connections_reset_as_soon_as_they_are_made_never_close_the_listener(environment, monkeypatch):
    """Without a token and without one byte. On Windows such a reset fails the accept, and asyncio closed the listener."""
    import struct
    lexical(monkeypatch)
    with serving() as running:
        running.until("ready", status=200)
        for _ in range(300):
            with socket.socket() as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0))
                sock.settimeout(WAIT_S)
                sock.connect(("127.0.0.1", running.port))
        with socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S):       # a new connection, not a kept one
            pass
        assert raw(running, b"Content-Length: 2\r\n", b"[]").startswith(b"HTTP/1.1 ")


class Listener:
    """What ``Accepting`` asks a listening socket, and an ``accept`` that answers as the proactor of Windows does."""

    def __init__(self, *answers):
        self.answers, self.open, self.pending, self.accepts = list(answers), True, None, 0

    def fileno(self):
        return 7 if self.open else -1

    def accept(self, listener):
        assert listener is self
        self.accepts += 1
        answer = self.answers.pop(0)
        if isinstance(answer, tuple):                    # said by AcceptEx itself, before anything is pending
            raise answer[0]
        self.pending = asyncio.get_running_loop().create_future()
        if isinstance(answer, BaseException):
            self.pending.set_exception(answer)
        elif answer is not None:
            self.pending.set_result((answer, ("127.0.0.1", 1)))
        return self.pending


def winerror(number):
    exc = OSError(22, "synthetic")
    exc.winerror = number                                # an attribute that only Windows gives by itself
    return exc


def accepting(listener):
    return http_protocol.Accepting(listener.accept, listener, loop=asyncio.get_running_loop())


def test_an_accept_goes_on_to_the_next_connection_after_each_one_that_was_lost():
    async def scenario():
        for number in sorted(http_protocol.LOST_WINERRORS):
            listener = Listener(winerror(number), (winerror(number),), winerror(number), "a connection")
            assert await asyncio.wait_for(accepting(listener), WAIT_S) == ("a connection", ("127.0.0.1", 1)) and listener.accepts == 4
    asyncio.run(scenario())


def test_an_accept_that_fails_for_another_reason_fails_as_before():
    async def scenario():
        for number in (10024, 10055, 995, None):         # no descriptor, no buffer, the listener closed; and no Windows error
            other = winerror(number) if number else OSError(22, "synthetic")
            listener = Listener(other, "never")
            with pytest.raises(OSError) as met:
                await accepting(listener)
            assert met.value is other and listener.accepts == 1
            with pytest.raises(OSError):                 # at once, or after a lost connection
                accepting(Listener((other,)))
            with pytest.raises(OSError) as met:
                await accepting(Listener(winerror(64), (other,)))
            assert met.value is other
        closed = Listener(winerror(64), "never")
        future = accepting(closed)
        closed.open = False                              # the server ends: nothing more is accepted
        with pytest.raises(OSError):
            await future
        assert closed.accepts == 1
    asyncio.run(scenario())


def test_an_accept_is_cancelled_at_once_with_the_one_that_is_pending():
    class Connection:
        closed = False

        def close(self):
            self.closed = True

    async def scenario():
        listener = Listener(winerror(64), None)
        future = accepting(listener)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert listener.accepts == 2 and not listener.pending.done()
        assert future.cancel() and listener.pending.cancelled() and future.cancelled()      # before any turn of the loop
        listener = Listener(None)                        # cancelled from below: said above
        future = accepting(listener)
        listener.pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await future
        late = Connection()                              # it came as the server ended: closed, not leaked
        future = accepting(Listener(late))
        future.cancel()
        await asyncio.sleep(0)
        assert late.closed and future.cancelled()
    asyncio.run(scenario())


def test_only_the_task_that_nobody_reads_of_a_lost_accept_is_left_unsaid():
    async def accept_coro(exc):
        raise exc

    async def other(exc):
        raise exc

    async def scenario():
        said = []
        for coroutine in (accept_coro, other):
            for exc in (winerror(64), winerror(10024), ValueError("x")):
                task = asyncio.ensure_future(coroutine(exc))
                await asyncio.wait([task])
                said.append(http_protocol.about_a_lost_accept({"message": "m", "exception": task.exception(), "future": task}))
        assert said == [True, False, False, False, False, False]
        assert not http_protocol.about_a_lost_accept({"message": "m", "exception": winerror(64), "socket": 1})
        assert not http_protocol.about_a_lost_accept({"message": "m"})
    asyncio.run(scenario())


def test_the_server_runs_on_the_loop_that_keeps_its_listener(monkeypatch):
    """Windows: the loop itself; elsewhere asyncio's own, even where uvloop is installed (uvicorn's "auto" would take it):
    the bound of a stranger's reads is a setting of asyncio's transport."""
    import inspect
    from uvicorn import Config
    assert "loop=KEEPING_LOOP" in inspect.getsource(server._serve_http)
    if sys.platform != "win32":
        taken, adapter = object(), types.ModuleType("uvicorn.loops.uvloop")
        adapter.uvloop_loop_factory = lambda use_subprocess=False: taken
        monkeypatch.setitem(sys.modules, "uvloop", types.ModuleType("uvloop"))          # installed, whatever this machine has;
        monkeypatch.setitem(sys.modules, "uvicorn.loops.uvloop", adapter)               # nothing of it stays after the test
        assert Config(None, loop="auto", log_config=None).get_loop_factory() is taken   # the control of this test
        assert Config(None, loop=http_protocol.KEEPING_LOOP, log_config=None).get_loop_factory() is asyncio.SelectorEventLoop
        return
    loop = Config(None, loop=http_protocol.KEEPING_LOOP, log_config=None).get_loop_factory()()
    try:
        assert isinstance(loop, asyncio.ProactorEventLoop) and isinstance(loop._proactor, http_protocol._KeepingProactor)
    finally:
        loop.close()


def test_a_body_larger_than_the_old_limit_of_the_sdk_is_served(environment, monkeypatch):
    lexical(monkeypatch)
    with serving() as running:
        running.until("ready", status=200)
        answer = running.call("memory_search_occurrences", {"keyword": "x", "project": "p", "unknown": "y" * (5 * 2 ** 20)})
        assert answer["ok"] is False and "unknown" in answer["error"]          # it reached the validation of the tool
        refused = running.rpc("tools/call", {"name": "memory_status", "arguments": {"unknown": "y" * LIMITS.body_bytes}})
        assert refused.status_code == 413 and refused.json()["outcome"] == "not_started"


def test_the_25_tools_pass_the_guard_and_the_authorization(environment, monkeypatch):
    """Every tool is dispatched: what comes back is an answer of the tool (or of its validation), never of the guard."""
    lexical(monkeypatch)
    with serving() as running:
        running.until("ready", status=200)
        assert len(server.TOOL_MODELS) == 25
        for name in server.TOOL_MODELS:
            answer = running.call(name, {"surely_undeclared": 1})
            if name == "memory_session_brief":      # its compact refusal never repeats an argument
                assert answer["code"] == "brief_unavailable"
            else:
                assert "surely_undeclared" in answer["error"], name


# =================================================================================== the real relay
MUTATION = {"name": "n", "text": "ONCE", "project": "p", "request_id": "same-id"}


def relayed(environment, monkeypatch, scenario):
    async def main(settings):
        async with anyio.create_task_group() as group:
            rel, durable, _, _ = await relay.start_upstream(settings, group)
            try:
                with anyio.fail_after(WAIT_S):
                    return await scenario(durable)
            finally:
                durable.close()
                await rel.aclose()
    lexical(monkeypatch)
    with serving() as running:
        running.until("ready", status=200)
        return anyio.run(main, settings_of(running)), block(running)


async def refusal(durable, arguments):
    from memory_os_v4.ops.durable_relay import PreflightRefusal
    with pytest.raises(PreflightRefusal) as caught:
        await durable.call("memory_block_set", arguments)
    return caught.value.details


async def unresolved(durable):
    return (await durable.call("memory_request_status", {})).structuredContent["unresolved_count"]


def test_a_mutation_refused_by_the_rate_is_final_then_runs_once_under_the_same_request_id(environment, monkeypatch):
    """The preflight passes, the CALL ITSELF gets the 429 (after the journal said ``sending``)."""
    real, armed = http_security._Pace.reserve, []
    monkeypatch.setattr(http_security._Pace, "reserve", lambda self, longest: armed.pop() if armed else real(self, longest))
    dispatched, original = [], server.dispatch

    def dispatch(name, arguments):
        answer = original(name, arguments)
        dispatched.append(name)
        if arguments.get("operation") == "memory_block_set" and not preflights:         # the first preflight, served
            preflights.append(answer)
            armed.append(None)
        return answer
    monkeypatch.setattr(server, "dispatch", dispatch)
    preflights = []

    async def scenario(durable):
        details = await refusal(durable, MUTATION)
        assert "memory_block_set" not in dispatched
        left = await unresolved(durable)
        answer = json.loads((await durable.call("memory_block_set", MUTATION)).content[0].text)
        return details, left, answer, await unresolved(durable)
    (details, left, answer, after), text = relayed(environment, monkeypatch, scenario)
    assert details["code"] == "rate_limited" and details["outcome"] == "not_started" and details["retryable"] is True
    assert details["attempt_outcome"] == "refused_before_execution" and details["logical_status_required"] is False
    assert (left, after) == (0, 0) and answer["chars"] == 4 and text == "ONCE"
    assert dispatched.count("memory_block_set") == 1 and preflights[0]["contract"] == "l3-v2" and armed == []


def test_a_mutation_beyond_the_body_limit_is_final_and_nothing_was_sent(environment, monkeypatch):
    monkeypatch.setattr(http_security, "LIMITS", Limits(body_bytes=20_000))

    async def scenario(durable):
        details = await refusal(durable, {**MUTATION, "text": "x" * 30_000})
        left = await unresolved(durable)
        served = json.loads((await durable.call("memory_block_set", {**MUTATION, "request_id": "smaller"})).content[0].text)
        return details, left, served
    (details, left, served), text = relayed(environment, monkeypatch, scenario)
    assert details["code"] == "payload_too_large" and details["mutation_sent"] is False
    assert details["retryable"] is False and left == 0 and served["chars"] == 4 and text == "ONCE"


def test_a_body_of_nine_mib_gets_its_answer_through_the_relay_although_the_connection_is_closed(environment, monkeypatch):
    """The 413 leaves without reading: the relay is still sending. It must learn the refusal, not a lost connection."""
    async def scenario(durable):
        return await refusal(durable, {**MUTATION, "text": "x" * (9 * 2 ** 20)}), await unresolved(durable)
    (details, left), text = relayed(environment, monkeypatch, scenario)
    assert details["outcome"] == "not_started" and details["mutation_sent"] is False and left == 0 and text == ""
    assert details["code"] == "payload_too_large" or sys.platform == "win32" and details["code"] == "preflight_unavailable"


# =================================================================================== one bad client next to the others
RUNAWAY = """
import socket, sys
port, token = int(sys.argv[1]), sys.argv[2]
ask = ("POST /mcp/ HTTP/1.1\\r\\nHost: 127.0.0.1:%d\\r\\nAuthorization: Bearer %s\\r\\nContent-Type: application/json\\r\\n"
       "Accept: application/json, text/event-stream\\r\\nContent-Length: 5\\r\\n\\r\\n{bad}" % (port, token)).encode()
seen = {}
sock = socket.create_connection(("127.0.0.1", port))
print("ready", flush=True)
while True:
    try:
        sock.sendall(ask)
        status = sock.recv(65536)[9:12].decode() or "closed"
        if status == "closed":
            raise OSError
    except OSError:
        try:
            sock = socket.create_connection(("127.0.0.1", port))
        except OSError:
            break
"""


def test_a_client_that_ignores_every_429_costs_a_real_relay_none_of_its_calls(environment, monkeypatch):
    """The panic of v1: the 429 came at once, the client in a loop took every turn, a relay was served nothing. Small
    limits, so that the loop meets them whatever the machine; the real ones: ``bench/hostile_450.py``."""
    import subprocess
    monkeypatch.setattr(http_security, "LIMITS", Limits(rate_per_s=40, burst=10, connection_per_s=1000, connection_burst=10))
    lexical(monkeypatch)
    token = read_token(OpsSettings.from_env().token_file)

    async def main(settings):
        async with anyio.create_task_group() as group:
            rel, durable, _, _ = await relay.start_upstream(settings, group)
            try:
                for turn in range(10):
                    call = {**MUTATION, "name": f"n{turn}", "request_id": f"r{turn}"}
                    assert json.loads((await durable.call("memory_block_set", call)).content[0].text)["chars"] == 4
                return await unresolved(durable)
            finally:
                durable.close()
                await rel.aclose()
    with serving() as running:
        running.until("ready", status=200)
        process = subprocess.Popen([sys.executable, "-c", RUNAWAY, str(running.port), token], stdout=subprocess.PIPE)
        try:
            assert process.stdout.readline().strip() == b"ready"
            assert anyio.run(main, settings_of(running)) == 0
            made = guard_of(running)
            assert process.poll() is None and made._rate.due() > 0 and len(made._own) >= 2      # the budget was spent: by it
        finally:
            process.kill()
            process.wait()


def guard_of(running):
    app = server._http_server.config.loaded_app
    while not isinstance(app, LocalHTTPGuard):
        app = app.app
    return app


# =================================================================================== the connection, before the guard
def stranger(running, pieces: bytes, *, token=None):
    """A request in fragments that never ends; what comes back, and the bytes that were accepted before the close."""
    lines = [b"POST /mcp/ HTTP/1.1", b"Host: 127.0.0.1:%d" % running.port, b"Content-Type: application/json",
             b"Accept: application/json, text/event-stream", b"Transfer-Encoding: chunked"]
    lines += [b"Authorization: " + token.encode()] if token else []
    sent, data = 0, b""
    with socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S) as sock:
        try:
            sock.sendall(b"\r\n".join(lines) + b"\r\n\r\n")
            while sent < 64 * 2 ** 20:
                sock.sendall(pieces)
                sent += len(pieces)
        except OSError:
            pass
        try:
            while chunk := sock.recv(65536):
                data += chunk
        except OSError:
            pass
    return data, sent


class Parsed:
    """How many fragments the parser produced, over all the connections."""

    def __init__(self, monkeypatch):
        import h11
        self.count, real = 0, h11.Connection.next_event

        def next_event(connection):
            event = real(connection)
            self.count += isinstance(event, h11.Data)
            return event
        monkeypatch.setattr(h11.Connection, "next_event", next_event)


ONE_BYTE = b"1\r\nx\r\n" * 10922


def test_without_the_token_a_body_is_neither_read_nor_parsed_and_the_connection_is_closed(environment, monkeypatch):
    """Its answer waits (no reserve left for strangers): meanwhile, nothing more of it is parsed."""
    lexical(monkeypatch)
    monkeypatch.setattr(http_security, "LIMITS", Limits(strangers_burst=0, strangers_per_s=0.001))
    parsed = Parsed(monkeypatch)
    with serving() as running:
        with socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S) as sock:
            sock.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n" % running.port)
            deadline = time.monotonic() + WAIT_S
            while not strangers(running) and time.monotonic() < deadline:   # accepted, its head not whole
                time.sleep(0.005)
            assert len(strangers(running)) == 1
            sock.sendall(b"\r\n")
            sent, deadline = time.monotonic(), time.monotonic() + WAIT_S
            while strangers(running) and time.monotonic() < deadline:       # a whole head: no longer a stranger,
                time.sleep(0.005)
            assert not strangers(running) and time.monotonic() - sent < 0.5    # while its answer still waits (1 s)
            sock.settimeout(WAIT_S)
            assert sock.recv(65536).startswith(b"HTTP/1.1 401")
        data, sent = stranger(running, ONE_BYTE)
        assert sent < 8 * 2 ** 20 and (data == b"" or data.startswith(b"HTTP/1.1 401"))
        assert parsed.count <= http_protocol.SLICE // 6             # what came in the same slice as the head, never more
        data, sent = stranger(running, ONE_BYTE, token="Bearer " + "w" * 43)
        assert sent < 8 * 2 ** 20 and parsed.count <= 2 * http_protocol.SLICE // 6


def test_with_the_token_the_fragments_of_one_body_are_bounded(environment, monkeypatch):
    lexical(monkeypatch)
    monkeypatch.setattr(http_security, "LIMITS", Limits(fragments=3000))
    parsed = Parsed(monkeypatch)
    with serving() as running:
        token = running.client.headers["Authorization"]
        data, sent = stranger(running, ONE_BYTE, token=token)
        assert sent < 8 * 2 ** 20 and parsed.count == 3001 and (data == b"" or data.startswith(b"HTTP/1.1 400"))
        call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "pad": "x" * 2800}).encode()
        pieces = b"".join(b"1\r\n%c\r\n" % byte for byte in call) + b"0\r\n\r\n"
        assert len(call) < 3000 and raw(running, b"Transfer-Encoding: chunked\r\n", pieces).startswith(b"HTTP/1.1 200")


def test_the_connections_without_the_token_are_few_and_short_and_never_push_out_a_known_one(environment, monkeypatch):
    lexical(monkeypatch)
    monkeypatch.setattr(http_security, "LIMITS", Limits(strangers=4, stranger_s=3.0))
    monkeypatch.setitem(http_security.BUDGET, "strangers", 1024)
    with serving() as running:
        assert running.get("/health")[0] == 200                     # known, and kept alive
        idle = [socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S) for _ in range(12)]
        try:
            assert [closing(sock, 0.5) for sock in idle] == [True] * 8 + [False] * 4      # the oldest go, at once
            assert running.get("/health")[0] == 200 and len(known := strangers(running)) <= 4
            assert [closing(sock, WAIT_S) for sock in idle[8:]] == [True] * 4      # then the others, with the time
            assert not known
            assert running.get("/health")[0] == 200
        finally:
            for sock in idle:
                sock.close()


def strangers(running):
    """Empty until the server has made its first connection: the system accepts one before the loop of the server sees it."""
    return getattr(server._http_server.server_state, "memory_os_strangers", {})


def closing(sock, within: float) -> bool:
    sock.settimeout(within)
    try:
        return sock.recv(1) == b""
    except socket.timeout:
        return False
    except ConnectionError:
        return True


def test_two_requests_sent_in_advance_are_both_answered_and_judged(environment, monkeypatch):
    lexical(monkeypatch)
    monkeypatch.setattr(http_security, "LIMITS", Limits(strangers_burst=0))
    parsed = Parsed(monkeypatch)
    with serving() as running:
        token = running.client.headers["Authorization"].encode()
        one = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: %s\r\n\r\n" % (running.port, token)
        with socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S) as sock:
            sock.sendall(one + one + one.replace(token, b"Bearer wrong") + one)
            data = b""
            while chunk := sock.recv(65536):
                data += chunk
        assert re.findall(rb"HTTP/1\.1 (\d+)", data) == [b"200", b"200", b"401"]     # closed there: the fourth is not served
        # the end of the first request never lets the body of the next one, still to be judged, be parsed
        stranger = (b"POST /mcp/ HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nTransfer-Encoding: chunked\r\n\r\n" % running.port
                    + ONE_BYTE * 40)
        before = parsed.count
        with socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S) as sock:
            try:
                sock.sendall(one + stranger)
                while sock.recv(65536):
                    pass
            except OSError:         # closed with bytes unread: a reset, on some systems
                pass
        assert parsed.count - before <= http_protocol.SLICE // 6


def test_a_get_outside_mcp_is_a_call_and_only_get_mcp_is_a_stream():
    made, _, _ = guard(streams=0)
    assert asyncio.run(ask(made, method="GET", path="/other"))[0] == 200
    assert asyncio.run(ask(made, method="GET", path="/mcp"))[0] == 429
    assert asyncio.run(ask(made, method="POST", path="/mcp/"))[0] == 200


def test_a_stranger_reads_little_until_its_head_is_whole_and_a_silent_one_goes_before_one_that_spoke(environment, monkeypatch):
    lexical(monkeypatch)
    monkeypatch.setattr(http_security, "LIMITS", Limits(strangers=3, stranger_s=WAIT_S))
    monkeypatch.setitem(http_security.BUDGET, "strangers", 1024)
    with serving() as running:
        head = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: %s\r\n" % (
            running.port, running.client.headers["Authorization"].encode())
        talking = socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S)
        talking.sendall(head[:20])                          # a head that is not whole yet
        silent = [socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S) for _ in range(2)]
        try:
            deadline = time.monotonic() + WAIT_S
            while len(table := strangers(running)) < 3 and time.monotonic() < deadline:     # read again: it has no table
                time.sleep(0.01)                                                            # before its first connection
            assert {vars(one.transport).get("max_size") for one in table} == {
                None if sys.platform == "win32" else http_protocol.STRANGER_READ}       # the proactor has no such setting
            late = socket.create_connection(("127.0.0.1", running.port), timeout=WAIT_S)       # one too many
            assert closing(silent[0], 2.0) and not closing(talking, 0.3) and not closing(silent[1], 0.3)
            talking.sendall(head[20:] + b"\r\n")
            assert talking.recv(65536).startswith(b"HTTP/1.1 200")
            assert all(one.transport is not None and "max_size" not in vars(one.transport) for one in list(table)
                       if one._spoke) and len(table) == 2         # the head made it known: no longer counted
            late.close()
        finally:
            talking.close()
            for one in silent:
                one.close()


LIMITED_SERVER = """
import resource, sys
resource.setrlimit(resource.RLIMIT_NOFILE, (int(sys.argv[2]), int(sys.argv[2])))
from memory_os_v4 import server
sys.argv[1:] = ["--transport", "http", "--port", sys.argv[1]]
server.run()
"""


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: the descriptors of a process are limited by setrlimit")
@pytest.mark.parametrize("descriptors", [256, 1024])
def test_1100_silent_connections_never_take_the_descriptors_of_the_owner(tmp_path, descriptors):
    """The bloquant of the second review: with 1 024 strangers allowed and 256 descriptors, nobody could connect."""
    import resource
    import subprocess
    import test_logfile_440 as log440
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < 1300:
        resource.setrlimit(resource.RLIMIT_NOFILE, (min(4096, hard), hard))
    env = log440.server_env(tmp_path, MEMORY_V4_RETRIEVAL_PROFILE="lexical", MEMORY_V4_LOG_FILE="-")
    env.pop("MEMORY_V4_EMBED_MODEL")
    port, token = log440.free_port(), read_token(tmp_path / "token")
    err = tmp_path / "server.stderr"
    with open(err, "wb") as stream:
        process = subprocess.Popen([sys.executable, "-B", "-c", LIMITED_SERVER, str(port), str(descriptors)], env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stream)
    silent = []
    try:
        log440.wait_health(process, err, port, token)
        for _ in range(1100):
            try:
                silent.append(socket.create_connection(("127.0.0.1", port), timeout=2))
            except OSError:
                pass                        # the listen queue was full: what a flood also meets
        served = 0
        for _ in range(15):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
                    sock.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n"
                                 b"Connection: close\r\n\r\n" % (port, token.encode()))
                    served += sock.recv(65536).startswith(b"HTTP/1.1 200")
            except OSError:
                pass
        assert served == 15, err.read_text(errors="replace")[-2000:]
        assert "Too many open files" not in err.read_text(errors="replace")
    finally:
        for sock in silent:
            sock.close()
        process.terminate()
        process.wait(timeout=60)


def test_the_refusals_that_wait_are_as_few_as_the_descriptors_allow(monkeypatch):
    made, _, _ = guard(strangers_per_s=0.001, strangers_burst=0)
    monkeypatch.setitem(http_security.BUDGET, "strangers", 2)

    async def main():
        made._sleep = held = Held()
        slowed = [asyncio.create_task(ask(made, auth=AUTH[:1], client=n)) for n in range(2)]
        await held.until(2)
        assert (await ask(made, auth=AUTH[:1], client=9))[0] == 401 and len(held.asked) == 2      # at once
        held.release()
        assert [(await each)[0] for each in slowed] == [401, 401] and made._slowed == 0
    asyncio.run(asyncio.wait_for(main(), WAIT_S))


def test_a_connection_that_waits_in_the_system_counts_as_having_spoken():
    class Sock:
        def __init__(self, answer):
            self.answer = answer

        def recv(self, size, flags):
            assert (size, flags) == (1, socket.MSG_PEEK)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
    one = http_protocol.GuardedProtocol.__new__(http_protocol.GuardedProtocol)
    for answer, spoken in ((b"G", True), (b"", False), (BlockingIOError(), False), (OSError(), False)):
        one._spoke = False
        one.transport = type("T", (), {"_sock": Sock(answer)})()
        assert one.spoken() is spoken
    one.transport = object()                                    # another transport: nothing to look at
    one._spoke = False
    assert one.spoken() is False


class BareTransport:
    """What a transport written in C shows (uvloop's): the methods of asyncio, no ``__dict__``, no ``max_size``, no ``_sock``."""
    __slots__ = ("sent", "closed", "paused")

    def __init__(self):
        self.sent, self.closed, self.paused = b"", False, False

    def get_extra_info(self, name, default=None):
        return default

    def write(self, data):
        self.sent += data

    def is_closing(self):
        return self.closed

    def close(self):
        self.closed = True

    abort = close

    def pause_reading(self):
        self.paused = True

    def resume_reading(self):
        self.paused = False


def test_a_transport_without_a_dict_is_served_like_any_other():
    """The first P2 of 4.5.0: with uvloop installed, ``vars(transport)`` raised at the first head and nobody was answered."""
    from uvicorn import Config
    from uvicorn.server import ServerState
    with pytest.raises(TypeError):
        vars(BareTransport())                               # the control of this test

    async def scenario():
        app, transport = App(), BareTransport()
        one = http_protocol.GuardedProtocol(Config(app, lifespan="off", log_config=None), ServerState(), {},
                                            _loop=asyncio.get_running_loop())
        one.connection_made(transport)
        assert one in one._strangers
        for number in (1, 2):                               # the connection is kept: a second request on it
            one.data_received(b"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Length: 4\r\n\r\nbody")
            deadline = time.monotonic() + WAIT_S
            while transport.sent.count(b"served") < number or transport.paused:
                assert time.monotonic() < deadline and not transport.closed, transport.sent
                await asyncio.sleep(0.001)
            assert one not in one._strangers and app.bodies == [b"body"] * number
        assert transport.sent.count(b"HTTP/1.1 200 OK") == 2
        one.connection_lost(None)
    asyncio.run(scenario())


def test_the_server_listens_with_a_small_backlog_and_the_guarded_protocol(monkeypatch):
    import uvicorn
    seen = {}

    class Config:
        def __init__(self, app, **arguments):
            seen.update(arguments)
            raise SystemExit(0)
    monkeypatch.setattr(uvicorn, "Config", Config)
    with pytest.raises(SystemExit):
        server._serve_http("app", "127.0.0.1", 9, lambda: None)
    assert seen["backlog"] == LIMITS.accept_batch == 64 and seen["http"] is http_protocol.GuardedProtocol
