"""4.4.0, Lot 5 (review of Codex round 1, point B): the ports the shared test helper ``ui_client_440`` draws or
produces are never 8765 (the production service, B8) nor 8766 (the recommended port of the ssh bridge, D13), even
when the OS draws them.

The OS is SIMULATED: ``ui_client_440.socket`` is replaced by a stand-in whose sockets are REAL and bound for real on
port 0 (ephemeral; any other bind is refused before the system call), but report a forced port (8765, then 8766) for
the first draws. Those ports are thus drawn without ever being bound nor reached; the network calls of the helper
(``urlopen``, ``Popen``) are replaced by recorders that must stay empty. The oracle uses LITERAL ports, independent of
``ui_client_440.FORBIDDEN_PORTS`` (a set that loses one of them fails here); the parameter ids never contain a port.
A new lexical module, portable (no OS-specific assertion).

Complement (verifier of cr1b-freeport): a port is refused however its readers spell it, each spelling proved by the
reader itself, never by the helper (``int()``, the server's ``MEMORY_V4_PORT``; ``urlsplit``, the product's
``validate_url``; ``urllib.request`` and ``http.client``, ``http_rpc``, parsed WITHOUT any connection); a forbidden
port drawn stays bound while the next port is drawn (the module docstring of the helper).
"""
from __future__ import annotations

import http.client
import itertools
import socket
import subprocess
import types
import urllib.error
import urllib.parse
import urllib.request

import pytest

import ui_client_440 as ui

NEVER = {"production": 8765, "bridge": 8766}       # the oracle: literal ports
DRAW_CAP = 16           # the stand-in refuses more draws: an unbounded loop fails here instead of hanging


class SimulatedOS:
    """Stands for the ``socket`` module inside ``ui_client_440``: ``socket()`` gives a ``Drawn`` socket (a REAL socket
    whose ``getsockname`` reports the next forced port, if any). Every other attribute is the real module's."""

    def __init__(self, forced):
        self.forced = iter(forced)
        self.sockets: list = []
        self.open_at_draw: list = []        # at each draw: which earlier sockets are still open

    def __getattr__(self, name):
        return getattr(socket, name)

    def socket(self, *args, **kwargs):
        if len(self.sockets) >= DRAW_CAP:
            raise RuntimeError(f"more than {DRAW_CAP} draws: the draw has no bound")
        self.open_at_draw.append([earlier.real.fileno() != -1 for earlier in self.sockets])
        drawn = Drawn(socket.socket(*args, **kwargs), next(self.forced, None))
        self.sockets.append(drawn)
        return drawn

    def all_closed(self) -> bool:
        return bool(self.sockets) and all(drawn.real.fileno() == -1 for drawn in self.sockets)


class Drawn:
    """A real socket, bound for real ONLY on port 0 (any other address is refused before the system call), whose
    ``getsockname`` reports ``forced`` (if not None) instead of the port the OS drew (kept in ``real_port``)."""

    def __init__(self, real: socket.socket, forced):
        self.real, self.forced = real, forced
        self.bound = None
        self.real_port = None

    def bind(self, address):
        self.bound = tuple(address)
        if self.bound[1] != 0:
            raise PermissionError(f"the stand-in binds only port 0, not {self.bound!r}")
        self.real.bind(address)
        self.real_port = self.real.getsockname()[1]

    def getsockname(self):
        host, port = self.real.getsockname()
        return host, port if self.forced is None else self.forced

    def close(self):
        self.real.close()

    def fileno(self):
        return self.real.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Recorder:
    """Stands for a module inside ``ui_client_440``: ``name`` is recorded and refused (no network call, no child);
    every other attribute is the real module's."""

    def __init__(self, module, name: str, calls: list):
        self._module, self._name, self._calls = module, name, calls

    def __getattr__(self, attribute):
        if attribute != self._name:
            return getattr(self._module, attribute)

        def refused(*args, **kwargs):
            self._calls.append((self._name, args))
            raise ConnectionRefusedError(f"recorder: {self._name} must not be reached")
        return refused


def url_port(url: str) -> int:
    return urllib.parse.urlsplit(url).port


def assert_never(port: int) -> None:
    assert isinstance(port, int) and 0 < port <= 65535 and port not in NEVER.values(), port


ORDERS = {"production-then-bridge": (8765, 8766), "bridge-then-production": (8766, 8765)}


@pytest.mark.parametrize("order", list(ORDERS.values()), ids=list(ORDERS))
def test_free_port_draws_again_when_the_os_draws_8765_then_8766(order, monkeypatch):
    """The OS draws 8765 then 8766 (simulated): ``free_port`` refuses both and returns the third draw, an ephemeral
    port; every socket was bound on port 0 only and is closed."""
    simulated = SimulatedOS(order)
    monkeypatch.setattr(ui, "socket", simulated)
    port = ui.free_port()
    assert_never(port)
    assert [drawn.forced for drawn in simulated.sockets] == [*order, None]
    assert port == simulated.sockets[2].real_port
    assert all(drawn.bound == ("127.0.0.1", 0) for drawn in simulated.sockets)
    assert simulated.all_closed()


@pytest.mark.parametrize("order", list(ORDERS.values()), ids=list(ORDERS))
def test_child_env_never_produces_8765_nor_8766_when_the_os_draws_them(order, monkeypatch, tmp_path):
    """The same draws through ``child_env``: its ``MEMORY_V4_URL`` names the third draw, never 8765 nor 8766."""
    simulated = SimulatedOS(order)
    monkeypatch.setattr(ui, "socket", simulated)
    env = ui.child_env(tmp_path)
    url = env["MEMORY_V4_URL"]
    assert_never(url_port(url))
    assert all(f":{port}" not in url for port in NEVER.values()), url
    assert "MEMORY_V4_PORT" not in env
    assert [drawn.forced for drawn in simulated.sockets] == [*order, None]
    assert url == f"http://127.0.0.1:{simulated.sockets[2].real_port}/mcp/"
    assert all(drawn.bound == ("127.0.0.1", 0) for drawn in simulated.sockets)
    assert simulated.all_closed()


def test_the_draw_is_bounded_when_the_os_keeps_drawing_8765_and_8766(monkeypatch, tmp_path):
    """An OS that only ever draws 8765 and 8766 (simulated): ``free_port`` and ``child_env`` fail (an
    ``AssertionError``) after a bounded number of draws (at most one per forbidden port, plus one), every socket
    closed; never a forbidden port returned, never an endless loop."""
    for call in (ui.free_port, lambda: ui.child_env(tmp_path / "env")):
        simulated = SimulatedOS(itertools.cycle(NEVER.values()))
        monkeypatch.setattr(ui, "socket", simulated)
        with pytest.raises(AssertionError):
            call()
        assert 1 <= len(simulated.sockets) <= len(NEVER) + 1
        assert all(drawn.bound == ("127.0.0.1", 0) for drawn in simulated.sockets)
        assert simulated.all_closed()


@pytest.mark.parametrize("port", list(NEVER.values()), ids=list(NEVER))
def test_given_ports_and_urls_naming_8765_or_8766_are_refused_before_any_network_call(port, monkeypatch, tmp_path):
    """A port or a URL GIVEN to the helper (``child_env``'s ``port`` or extra variables, ``assert_not_production``,
    ``stdio_exchange``, ``http_rpc``) naming 8765 or 8766 is refused (an ``AssertionError``) before any connection,
    any child process, and, for ``child_env``'s ``port``, before any file."""
    calls: list = []
    monkeypatch.setattr(ui, "socket", SimulatedOS(()))
    monkeypatch.setattr(ui, "subprocess", Recorder(subprocess, "Popen", calls))
    monkeypatch.setattr(ui, "urllib", types.SimpleNamespace(request=Recorder(urllib.request, "urlopen", calls),
                                                            parse=urllib.parse, error=urllib.error))
    url = f"http://127.0.0.1:{port}/mcp/"
    allowed = f"http://127.0.0.1:{ui.free_port()}/mcp/"

    with pytest.raises(AssertionError):
        ui.child_env(tmp_path / "given", port=port)
    assert not (tmp_path / "given").exists()
    for extra in ({"MEMORY_V4_URL": url}, {"MEMORY_V4_URL": url.rstrip("/").rsplit("/", 1)[0]},
                  {"MEMORY_V4_PORT": str(port)}, {"MEMORY_V4_PORT": port}):
        with pytest.raises(AssertionError):
            ui.child_env(tmp_path / "extra", **extra)
    for env in ({"MEMORY_V4_URL": url}, {"MEMORY_V4_URL": f"http://localhost:{port}"},
                {"MEMORY_V4_URL": allowed, "MEMORY_V4_PORT": str(port)}):
        with pytest.raises(AssertionError):
            ui.assert_not_production(env)
        with pytest.raises(AssertionError):
            ui.stdio_exchange(env, [ui.initialize(False)], timeout=5)
    with pytest.raises(AssertionError):
        ui.http_rpc(url, None, ui.request(1, "ping"), timeout=5)
    assert calls == []
    # the allowed ones are unchanged
    ui.assert_not_production({"MEMORY_V4_URL": allowed})
    assert ui.child_env(tmp_path / "allowed", port=url_port(allowed))["MEMORY_V4_URL"] == allowed


def test_a_forbidden_port_drawn_stays_bound_while_the_next_port_is_drawn(monkeypatch):
    """The helper's docstring: a forbidden port drawn by the OS (simulated) stays bound, so that the OS cannot draw it
    again, while the next port is drawn; every socket is closed once ``free_port`` returns."""
    for order in ORDERS.values():
        simulated = SimulatedOS(order)
        monkeypatch.setattr(ui, "socket", simulated)
        assert_never(ui.free_port())
        assert simulated.open_at_draw == [[], [True], [True, True]]
        assert simulated.all_closed()


def split_port(url: str):
    """The port ``urlsplit`` reads (the product's ``validate_url``), or None."""
    try:
        return urllib.parse.urlsplit(url).port
    except ValueError:
        return None


def urllib_port(url: str):
    """The port ``urllib.request.urlopen(url)`` would connect to, computed WITHOUT any connection: the host of
    ``Request`` (percent-decoded), whose port ``http.client.HTTPConnection`` reads; None if urlopen would refuse."""
    try:
        host = urllib.request.Request(url).host
        return http.client.HTTPConnection(host).port if host else None
    except (ValueError, http.client.HTTPException):
        return None


def url_spellings(port: int) -> dict:
    """URLs naming ``port`` that the B8 reading (``:<port>/`` or a final ``:<port>``) misses."""
    digits = str(port)
    return {"query": f"http://127.0.0.1:{digits}?x=1", "fragment": f"http://127.0.0.1:{digits}#f",
            "leading zero": f"http://127.0.0.1:0{digits}/mcp/",
            "tab, dropped by urlsplit": f"http://127.0.0.1:{digits[:2]}\t{digits[2:]}/mcp/",
            "sign, read by int()": f"http://127.0.0.1:+{digits}/mcp/",
            "underscore, read by int()": f"http://127.0.0.1:{digits[:3]}_{digits[3:]}/mcp/",
            "percent-encoded sign": f"http://127.0.0.1:%2B{digits}/mcp/",
            "percent-encoded digit": f"http://127.0.0.1:%3{digits[0]}{digits[1:]}/mcp/"}


@pytest.mark.parametrize("port", list(NEVER.values()), ids=list(NEVER))
def test_every_spelling_of_8765_or_8766_its_readers_accept_is_refused(port, monkeypatch, tmp_path):
    """A URL or a port naming 8765 or 8766 in a spelling one of its readers accepts (each proved by that reader, not by
    the helper) is refused (an ``AssertionError``) by ``assert_not_production``, ``child_env`` and ``http_rpc``, before
    any connection (and, for ``child_env``'s ``port``, before any file); values that name no port, or another port,
    pass unchanged (never an error)."""
    calls: list = []
    monkeypatch.setattr(ui, "socket", SimulatedOS(()))
    monkeypatch.setattr(ui, "subprocess", Recorder(subprocess, "Popen", calls))
    monkeypatch.setattr(ui, "urllib", types.SimpleNamespace(request=Recorder(urllib.request, "urlopen", calls),
                                                            parse=urllib.parse, error=urllib.error))
    other = ui.free_port()
    allowed = f"http://127.0.0.1:{other}/mcp/"

    for name, url in url_spellings(port).items():
        assert port in (split_port(url), urllib_port(url)), name
        with pytest.raises(AssertionError):
            ui.assert_not_production({"MEMORY_V4_URL": url})
        with pytest.raises(AssertionError):
            ui.http_rpc(url, None, ui.request(1, "ping"), timeout=5)
    digits = str(port)
    for value in (f"+{digits}", f" {digits} ", f"0{digits}", f"{digits[:1]}_{digits[1:]}"):
        assert int(value) == port                                   # the server: int(MEMORY_V4_PORT)
        with pytest.raises(AssertionError):
            ui.assert_not_production({"MEMORY_V4_URL": allowed, "MEMORY_V4_PORT": value})
        with pytest.raises(AssertionError):
            ui.child_env(tmp_path / "extra", MEMORY_V4_PORT=value)
        with pytest.raises(AssertionError):
            ui.child_env(tmp_path / "given", port=value)
    assert not (tmp_path / "given").exists()
    assert calls == []
    # what names no port, or another port, is unchanged: no refusal, no error; http_rpc reaches urlopen
    for value in ("", "abc", "\u00b2", f"+{other}"):
        ui.assert_not_production({"MEMORY_V4_URL": allowed, "MEMORY_V4_PORT": value})
    for url in url_spellings(other).values():
        assert other in (split_port(url), urllib_port(url))
        ui.assert_not_production({"MEMORY_V4_URL": url})
    with pytest.raises(ConnectionRefusedError):
        ui.http_rpc(f"http://127.0.0.1:+{other}/mcp/", None, ui.request(1, "ping"), timeout=5)
    assert [name for name, _ in calls] == ["urlopen"]
