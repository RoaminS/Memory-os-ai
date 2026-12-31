"""4.5.0, Lot 0: pytest plugin that replays chosen tests of ``v4/tests/test_service_411.py`` many times against SLOW fake
``launchctl`` / ``systemctl`` scripts. Never part of a suite: it proves that a test does not depend on the pace of the
machine (the "50 ms" stop of run c1-441-v1), and can be replayed at will, from the root of the checkout:

    python -m pytest -p tools.qualify413.slow_fakes_plugin --fakes-delay=0.2 --fakes-repeat=200 \\
        "v4/tests/test_service_411.py::test_backup_never_restarts_when_writer_seen_then_probe_fails"

``--fakes-delay``: the seconds every command of the fakes waits before it answers (their own ``delay`` hook, for every
verb). ``--fakes-repeat``: how many times each selected test runs, each time with its own fixtures.
"""
import pytest

VERBS = ("print", "bootstrap", "bootout", "show", "daemon-reload", "enable", "disable", "stop", "start")


def pytest_addoption(parser):
    parser.addoption("--fakes-delay", type=float, default=0.0)
    parser.addoption("--fakes-repeat", type=int, default=1)


def pytest_generate_tests(metafunc):
    metafunc.fixturenames.append("fakes_run")
    metafunc.parametrize("fakes_run", range(metafunc.config.getoption("--fakes-repeat")))


@pytest.fixture(autouse=True)
def slow_fakes(request, monkeypatch):
    """Every ``Scripts`` of the test is slow from its creation on; one that was never made fails the replay (a proof on
    nothing)."""
    made, original = [], request.module.Scripts.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.set(delay=dict.fromkeys(VERBS, request.config.getoption("--fakes-delay")))
        made.append(self)
    monkeypatch.setattr(request.module.Scripts, "__init__", init)
    yield
    assert made and all(fake.state()["delay"]["show"] == request.config.getoption("--fakes-delay") and fake.calls
                        for fake in made)
