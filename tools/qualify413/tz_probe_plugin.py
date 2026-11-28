"""4.2.0 (D3): pytest plugin of the TZ gate (``-p tz_probe_plugin``).

It records, IN the pytest process, the local UTC offset at session start and at session end, and the ``TZ`` value, as
JUnit global properties: the matrix then proves the zone of the suite itself, not only of a probe run beside it.
"""
import os
import time

import pytest


def _offset_minutes() -> str:
    return str(time.localtime().tm_gmtoff // 60)


def _xml(config):
    from _pytest.junitxml import xml_key
    return config.stash.get(xml_key, None)


def pytest_sessionstart(session):
    xml = _xml(session.config)
    if xml is not None:
        xml.add_global_property("tz_env", os.environ.get("TZ", ""))
        xml.add_global_property("tz_gmtoff_start_min", _offset_minutes())


@pytest.hookimpl(tryfirst=True)   # before junitxml writes the report in its own sessionfinish
def pytest_sessionfinish(session, exitstatus):
    xml = _xml(session.config)
    if xml is not None:
        xml.add_global_property("tz_gmtoff_end_min", _offset_minutes())
