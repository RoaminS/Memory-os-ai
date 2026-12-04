"""Load shared isolation even with v4/pyproject.toml or --confcutdir=v4.

4.3.0, W7-P1b r5: also registers ``secret_guard_430`` (the secrets of the native Windows guarantee tests never leave a
test through pytest; one module object, so one registry, for the plugin and every test module that imports it)."""
import importlib.util
from pathlib import Path
import sys

name = 'memory_home_isolation_pytest'
if name not in sys.modules:
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[2] / 'conftest.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
_home_isolation = sys.modules[name]

if 'secret_guard_430' not in sys.modules:
    spec = importlib.util.spec_from_file_location('secret_guard_430', Path(__file__).resolve().parent / 'secret_guard_430.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules['secret_guard_430'] = module
    spec.loader.exec_module(module)
_secret_guard = sys.modules['secret_guard_430']


def pytest_configure(config):
    if not config.pluginmanager.is_registered(_home_isolation):
        config.pluginmanager.register(_home_isolation, 'memory-home-isolation')
    if not config.pluginmanager.is_registered(_secret_guard):
        config.pluginmanager.register(_secret_guard, 'memory-secret-guard')
