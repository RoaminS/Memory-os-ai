"""Shared home isolation for the root test suite (tests of scripts, release tooling and evaluation).

4.1.3 (D2): nothing in this suite imports the legacy ``memory_os_ai`` package; 4.2.0 (D6) removed its sources
(``legacy/``) from the repository, the tag ``v4.1.3`` keeps them.
"""
import importlib.util
from pathlib import Path
import sys


def _shared_home_isolation():
    name = 'memory_home_isolation_pytest'
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / 'conftest.py')
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


_home_isolation = _shared_home_isolation()


def pytest_configure(config):
    if not config.pluginmanager.is_registered(_home_isolation):
        config.pluginmanager.register(_home_isolation, 'memory-home-isolation')


def _nobody_is_named():
    """4.5.0 (Lot 4): as in ``v4/tests``, the body of every test begins with nobody named; one module for the two suites."""
    name = 'nobody_is_named_450'
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / 'v4/tests' / (name + '.py'))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        module.install()
    return sys.modules[name]


_nobody = _nobody_is_named()
pytest_fixture_setup, pytest_runtest_call = _nobody.pytest_fixture_setup, _nobody.pytest_runtest_call
pytest_runtest_makereport = _nobody.pytest_runtest_makereport
