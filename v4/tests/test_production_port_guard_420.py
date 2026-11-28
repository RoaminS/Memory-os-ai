"""4.2.0 (D5): the shared test isolation refuses and records every connection to the production port 8765."""
import socket
import sys

import pytest


def _violations():
    return sys.modules["memory_home_isolation_pytest"].GUARD.violations


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "0.0.0.0", "192.0.2.1"])
def test_a_connection_to_the_production_port_is_refused_and_recorded(host):
    violations = _violations()
    before = len(violations)
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    for method in ("connect", "connect_ex"):
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            with pytest.raises(ConnectionRefusedError, match="production port 8765"):
                getattr(sock, method)((host, 8765))
    recorded = violations[before:]
    assert len(recorded) == 2 and all("production port 8765" in m for m in recorded)
    del violations[before:]          # expected here; anywhere else the shared fixture fails the test


def test_urllib_to_the_production_port_is_refused():
    import urllib.error
    import urllib.request
    violations = _violations()
    before = len(violations)
    with pytest.raises((urllib.error.URLError, ConnectionRefusedError)):
        urllib.request.urlopen("http://127.0.0.1:8765/health", timeout=1)
    assert any("production port 8765" in m for m in violations[before:])
    del violations[before:]


def test_another_port_is_not_recorded():
    violations = _violations()
    before = len(violations)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:   # a throwaway endpoint of the test itself
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(5)
            assert sock.connect_ex(server.getsockname()) == 0
    assert violations[before:] == []
