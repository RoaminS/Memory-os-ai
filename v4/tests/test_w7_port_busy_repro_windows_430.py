"""4.3.0, W7-P1b r3: the DISTINCT reproducer of the "busy port" behaviour measured on run 47116207067 (6699791).

A loopback port held by a program that never accepts (``listen(1)``, never served: its queue fills): the preview of
``memory-os-admin quickstart --profile lexical --clients vscode`` refuses (``port_or_label_occupied``), but the probe
of the apply then reads the port "free" (Windows refuses the next connection once the queue is full) and the apply
writes the token, the key, the store and its journal before failing with ``service_startup_failed``. The test states
the guarantee (Codex W7-P1b r1: "défaut fonctionnel observé"): the apply is refused at the preflight
(``preflight_refused``) and the whole profile and TEMP are what they were. It is RED until the product changes:
Romain decides between a product fix and a declared limit (P9, notes 4.3.0).

It is deliberately outside the gates: not in the P1 gate of windows-cell and not in the W4 step (whose inventory is
exact), never marked xfail (the repository has none). Its test exists ONLY when ``MEMORY_OS_W7_REPRO_PORT_BUSY=1``,
which the dedicated measurement step of ``windows-dev.yml`` sets (never blocking, ``continue-on-error``; its JUnit and
its ``W4-MEASURE`` line are kept in the ``windows-dev-w1`` artifact). Elsewhere this module defines no test at all
(as the branch of the other system in the native modules: no skip). The scenario "living listener" (a program that
accepts, as a server does) stays in ``test_service_windows_430.py`` (W4), green.

It runs the bare command of the wheel of this commit (venv of the cell lock, ``MEMORY_OS_W3_P4_EXACT``) through the W7
host of ``test_service_windows_430.py`` (a console of its own; raw outputs never leave the host; names only).
"""
from __future__ import annotations

import os

from test_service_windows_430 import WINDOWS, _w7_host, _w7_profile, measure

GATE = "MEMORY_OS_W7_REPRO_PORT_BUSY"


def test_windows_w7_repro_a_port_held_by_a_program_that_never_accepts_refuses_the_apply_and_writes_nothing(
        tmp_path):
    """The preview AND the apply refuse a port held by a listener that never accepts (backlog 1, never served), and
    nothing is written (whole profile and TEMP, object by object). POSIX counterpart of the guarantee:
    test_setup_lifecycle_410_setup::test_every_preflight_refusal_has_a_stable_code_and_writes_nothing[port-...]."""
    profile = _w7_profile(tmp_path / "port-saturated")
    case = {"name": "port-saturated", "home": str(profile.home), "temp": str(profile.temp), "env": profile.env,
            "listen": profile.port, "saturated": True,
            "commands": [("preview", ["quickstart", "--profile", "lexical", "--clients", "vscode"]),
                         ("apply", ["quickstart", "--profile", "lexical", "--clients", "vscode", "--apply"])]}
    first = _w7_profile(tmp_path / "host-profile")
    result = _w7_host(tmp_path, "w7_cases", first, cases=[case], planted={})
    runs = result["port-saturated"]
    summary = {label: {"rc": run["rc"], "codes": (run["out"] or {}).get("blocker_codes"),
                       "code": (run["out"] or {}).get("code"), "stage": (run["out"] or {}).get("stage"),
                       "changed": run["changed"]} for label, run in runs.items()}
    measure("w7_repro_port_saturated", **summary)
    preview, apply = runs["preview"], runs["apply"]
    assert preview["rc"] == 1 and preview["out"]["blocker_codes"] == ["port_or_label_occupied"], summary
    assert preview["changed"] == [], summary
    # the guarantee the reproducer states (red on 6699791 .. 4dbcf93: service_startup_failed after writes)
    assert apply["rc"] == 1 and apply["out"]["code"] == "preflight_refused", summary
    assert apply["changed"] == [], summary


# Defined only in the dedicated measurement step (see the module docstring); never collected elsewhere.
if not (WINDOWS and os.environ.get(GATE) == "1"):
    for _name in [name for name in globals() if name.startswith("test_")]:
        globals().pop(_name)
    globals().pop("_name", None)
