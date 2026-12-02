"""4.3.0, W7: pytest plugin of the Windows P1 gate (``-p p1_marker_plugin``), stdlib and pytest only.

It records, IN the pytest process, the exact inventory the gate judges: the number of items collected, every item
carrying a platform marker (``posix_only`` / ``windows_only``) with its arguments, seen BEFORE any deselection (``-m``,
``--deselect``), and every item deselected afterwards. The JSON goes to ``MEMORY_OS_P1_MARKERS_OUT`` (nothing is
written without it). Node ids are relative to ``v4`` (``tests/...``), as in the P1 lists.
"""
import json
import os

import pytest

PLATFORM_MARKERS = ("posix_only", "windows_only")
_STATE = {"collected": 0, "markers": {name: {} for name in PLATFORM_MARKERS}, "slow": [], "deselected": [], "ran": set()}


def _node(nodeid: str) -> str:
    return nodeid[3:] if nodeid.startswith("v4/") else nodeid


@pytest.hookimpl(tryfirst=True)       # before the deselection by -m and --deselect
def pytest_collection_modifyitems(session, config, items):
    _STATE["collected"] = len(items)
    for item in items:
        if item.get_closest_marker("slow") is not None:      # deselected by -m "not slow" (every P1 gate)
            _STATE["slow"].append(_node(item.nodeid))
        for name in PLATFORM_MARKERS:
            marks = list(item.iter_markers(name))
            if marks:
                _STATE["markers"][name][_node(item.nodeid)] = [
                    {"args": [str(arg) for arg in mark.args], "kwargs": sorted(mark.kwargs)} for mark in marks]


def pytest_deselected(items):
    _STATE["deselected"].extend(_node(item.nodeid) for item in items)


def pytest_runtest_logstart(nodeid, location):
    _STATE["ran"].add(_node(nodeid))       # one per item run (a JUnit report may hold two cases for one item)


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("MEMORY_OS_P1_MARKERS_OUT")
    if out:
        with open(out, "w", encoding="utf-8") as handle:
            json.dump({"collected": _STATE["collected"], "markers": _STATE["markers"], "slow": sorted(_STATE["slow"]),
                       "deselected": sorted(set(_STATE["deselected"])),
                       "ran": sorted(_STATE["ran"]), "exitstatus": int(exitstatus)}, handle,
                      indent=1, sort_keys=True)
