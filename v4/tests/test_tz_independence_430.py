"""4.3.0, W7 (contract 4.3.0 D17): the product does not depend on ``time.tzset``, absent on Windows.

The 5-zone matrix of ``test_time_policy_413.py`` needs ``time.tzset`` (it changes the zone of the process); on Windows
those cases are ``posix_only`` (family ``tzset-d17``) and the matrix stays the Linux CI gate plus the macOS local pass.
What Windows still proves, here and on every system: no module of the product calls or names ``tzset``, and the single
time policy (a naive date or date-time means UTC) gives the same values with ``time.tzset`` removed.
"""
import ast
from datetime import datetime, timezone
from pathlib import Path
import time

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "memory_os_v4"
MIDNIGHT_UTC = datetime(2026, 11, 26, tzinfo=timezone.utc).timestamp()
TEN_UTC = datetime(2026, 11, 26, 10, tzinfo=timezone.utc).timestamp()


def test_no_module_of_the_product_names_tzset():
    found = []
    for path in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Attribute) and node.attr == "tzset") or \
                    (isinstance(node, ast.Name) and node.id == "tzset") or \
                    (isinstance(node, ast.alias) and node.name == "tzset"):
                found.append(f"{path.relative_to(SRC)}:{node.lineno}")
    assert len(list(SRC.rglob("*.py"))) > 50 and found == []


def test_the_utc_policy_holds_without_tzset(monkeypatch):
    monkeypatch.delattr(time, "tzset", raising=False)
    assert not hasattr(time, "tzset")
    from memory_os_v4 import server
    from memory_os_v4.extract import _coerce_time
    from memory_os_v4.migrate import _parse_v3_timestamp
    from memory_os_v4.temporal import iso_to_timestamp, parse_absolute_dates
    for value, expected in (("2026-11-26", MIDNIGHT_UTC), ("2026-11-26T10:00", TEN_UTC),
                            ("2026-11-26T10:00:00", TEN_UTC), ("2026-11-26 10:00", TEN_UTC)):
        assert iso_to_timestamp(value) == expected, value
        assert _coerce_time(value) == expected, value
        assert server.parse_iso(value) == expected, value
        assert _parse_v3_timestamp(value) == expected, value
    assert iso_to_timestamp("2026-11-26T11:00+01:00") == TEN_UTC
    assert parse_absolute_dates("Deployed on 2026-11-26.") == [MIDNIGHT_UTC]
    assert parse_absolute_dates("on 26 November 2026") == [MIDNIGHT_UTC]
    with pytest.raises(ValueError, match="invalid ISO timestamp"):
        server.parse_iso("not a date")
