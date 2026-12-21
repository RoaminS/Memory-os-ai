"""4.1.3 single time policy: a naive date or date-time means UTC everywhere, whatever the server's time zone.

Before 4.1.3 explicit naive values (event_time, valid_from, valid_until, at_time) were read in the server's
LOCAL time zone while dates found in a fact's text and v3 timestamps were read in UTC (demo412, anomaly 6:
a same-day correction was refused or accepted depending on the host time zone).
"""
import time
from datetime import datetime, timezone

import pytest

from memory_os_v4 import Config, MemoryV4, server
from memory_os_v4.extract import _coerce_time
from memory_os_v4.migrate import _parse_v3_timestamp
from memory_os_v4.temporal import (NAIVE_TIME_NOTICE, begin_time_notices, end_time_notices, iso_to_timestamp,
                                   parse_absolute_dates, utc_date)

ZONES = ("UTC", "Europe/Paris", "America/New_York", "America/Los_Angeles", "Asia/Tokyo")
MIDNIGHT_UTC = datetime(2026, 11, 26, tzinfo=timezone.utc).timestamp()
TEN_UTC = datetime(2026, 11, 26, 10, tzinfo=timezone.utc).timestamp()


@pytest.fixture(params=ZONES)
def zone(request, monkeypatch):
    monkeypatch.setenv("TZ", request.param)
    time.tzset()
    yield request.param
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def memory(tmp_path, monkeypatch):
    with MemoryV4(config=Config(data_dir=str(tmp_path), store_backend="sqlite_s1", work_state=True,
                                embed_model="hash", hash_dim=16)) as m:
        monkeypatch.setattr(server, "_engine", m)
        yield m


@pytest.mark.posix_only("tzset-d17")
def test_every_entry_point_reads_a_naive_value_in_utc(zone):
    for value, expected in (("2026-11-26", MIDNIGHT_UTC), ("2026-11-26T10:00", TEN_UTC),
                            ("2026-11-26T10:00:00", TEN_UTC), ("2026-11-26 10:00", TEN_UTC)):
        assert iso_to_timestamp(value) == expected, (zone, value)
        assert _coerce_time(value) == expected, (zone, value)
        assert server.parse_iso(value) == expected, (zone, value)
        assert _parse_v3_timestamp(value) == expected, (zone, value)
    assert parse_absolute_dates("Deployed on 2026-11-26.") == [MIDNIGHT_UTC]


@pytest.mark.posix_only("tzset-d17")
def test_explicit_offsets_are_honoured_in_every_zone(zone):
    assert iso_to_timestamp("2026-11-26T10:00Z") == TEN_UTC
    assert iso_to_timestamp("2026-11-26T11:00+01:00") == TEN_UTC
    assert iso_to_timestamp("2026-11-26T02:00-08:00") == TEN_UTC
    assert server.parse_iso(TEN_UTC) == TEN_UTC and _coerce_time(TEN_UTC) == TEN_UTC
    assert server.parse_iso("") is None and _coerce_time("not a date") is None
    with pytest.raises(ValueError, match="invalid ISO timestamp"):
        server.parse_iso("not a date")


def test_only_an_accepted_naive_date_time_produces_a_notice():
    token = begin_time_notices()
    iso_to_timestamp("2026-11-26")              # a date alone: documented midnight UTC, no notice
    iso_to_timestamp("2026-11-26T10:00Z")       # explicit offset: no notice
    with pytest.raises(ValueError):
        iso_to_timestamp("2026-11-26T25:00")    # refused: never announced as read in UTC
    assert _coerce_time("tomorrow-ish") is None
    assert end_time_notices(token) == []
    token = begin_time_notices()
    assert _coerce_time(" 2026-11-26T10:00 ") == TEN_UTC   # blanks ignored on every entry point (as parse_iso)
    iso_to_timestamp("2026-11-26T11:00")
    notices = end_time_notices(token)
    assert notices == [NAIVE_TIME_NOTICE]       # one notice, the input value is never echoed
    assert "2026" not in str(notices)
    assert iso_to_timestamp("2026-11-26T11:00") == TEN_UTC + 3600   # outside a handler run: silent
    assert utc_date(2026, 11, 26) == MIDNIGHT_UTC


def _status(args, first):
    pre = server.local_call("memory_request_status", {"operation": "memory_add_facts", "arguments": args})
    query = {"request_id": args["request_id"], **{k: pre[k] for k in
             ("scope", "operation", "raw_args_sha256", "store_instance_id")}}
    return server.local_call("memory_request_status", query)


@pytest.mark.posix_only("tzset-d17")
def test_notice_lives_in_the_receipt_replay_status_reorder_restart(tmp_path, monkeypatch, zone):
    config = Config(data_dir=str(tmp_path), store_backend="sqlite_s1", work_state=True, embed_model="hash", hash_dim=16)
    args = {"project": "P", "request_id": "naive-receipt",
            "facts": [{"text": "Synthetic decision.", "event_time": "2026-11-26T10:00"}]}
    with MemoryV4(config=config) as m:
        monkeypatch.setattr(server, "_engine", m)
        first = server.local_call("memory_add_facts", args)
        assert first["added"] and first["time_notices"] == [NAIVE_TIME_NOTICE]
        assert m.store.get(first["added"][0]).event_time == TEN_UTC
        assert server.local_call("memory_add_facts", args) == first                       # direct replay
        reordered = {"facts": args["facts"], "request_id": args["request_id"], "project": "P"}
        assert server.local_call("memory_add_facts", reordered) == first                  # key order
        status = _status(args, first)
        assert status["status"] == "completed" and status["result"] == first            # what the relay replays
    with MemoryV4(config=config) as m:                                                  # restart
        monkeypatch.setattr(server, "_engine", m)
        assert server.local_call("memory_add_facts", args) == first
        assert _status(args, first)["result"] == first
    dated = {"project": "P", "facts": [{"text": "Another synthetic decision.", "event_time": "2026-11-26"}]}
    with MemoryV4(config=config) as m:
        monkeypatch.setattr(server, "_engine", m)
        result = server.local_call("memory_add_facts", dated)
        assert result["added"] and "time_notices" not in result
        assert m.store.get(result["added"][0]).event_time == MIDNIGHT_UTC


def test_refused_naive_value_gets_no_notice(memory):
    result = server.local_call("memory_search", {"project": "P", "query": "x", "at_time": "2026-11-26T25:00"})
    assert result.get("ok") is False and "time_notices" not in result


def _anomaly6(memory):
    """The demo412 anomaly 6 sequence: a fact dated 2026-11-26, then same-day replacements."""
    old = server.local_call("memory_add_facts", {"project": "pg-demo", "facts": [
        {"text": "For pg-demo staging the team chose PostgreSQL 17.", "event_time": "2026-11-26"}]})["added"][0]
    explicit = server.local_call("memory_add_facts", {"project": "pg-demo", "mode": "preview", "reason": "Plan change.",
                                                    "facts": [{"text": "Staging stays on PostgreSQL 16.",
                                                               "event_time": "2026-11-26", "replaces": [old]}]})
    from_text = server.local_call("memory_add_facts", {"project": "pg-demo", "mode": "preview", "reason": "Plan change.",
                                                     "facts": [{"text": "Staging stays on PostgreSQL 16 after the "
                                                                "change of plan on 2026-11-26.", "replaces": [old]}]})
    next_day = server.local_call("memory_add_facts", {"project": "pg-demo", "mode": "preview", "reason": "Plan change.",
                                                    "facts": [{"text": "Staging stays on PostgreSQL 16.",
                                                               "event_time": "2026-11-27", "replaces": [old]}]})
    return [(r.get("ok"), r.get("code")) for r in (explicit, from_text, next_day)]


@pytest.mark.posix_only("tzset-d17")
def test_anomaly6_same_day_correction_has_the_same_outcome_in_every_zone(memory, zone):
    # Both the explicit date and the date found in the text now mean midnight UTC: a replacement dated the
    # same day as its target is refused (not strictly after) in EVERY zone; the next day is accepted.
    assert _anomaly6(memory) == [(False, "invalid_correction_time"), (False, "invalid_correction_time"), (True, None)]


@pytest.mark.posix_only("tzset-d17")
def test_at_time_reads_a_naive_value_in_utc(memory, zone):
    server.local_call("memory_add_facts", {"project": "P", "facts": [
        {"text": "Synthetic orchid fact valid from ten.", "event_time": "2026-11-26T10:00Z"}]})
    def ids(at):
        found = server.local_call("memory_search", {"project": "P", "query": "synthetic orchid fact", "at_time": at})
        return found, [hit.get("id") or hit.get("item_id") for hit in found.get("results", found.get("hits", []))]
    before, before_ids = ids("2026-11-26T09:30")   # naive = 09:30 UTC in every zone: not yet valid
    after, after_ids = ids("2026-11-26T10:30")     # naive = 10:30 UTC in every zone: valid
    assert before_ids == [] and len(after_ids) == 1, (zone, before, after)
    assert before["time_notices"] == after["time_notices"] == [NAIVE_TIME_NOTICE]
    assert ids("2026-11-26T10:30+01:00")[1] == []  # explicit offset honoured: 09:30 UTC


@pytest.mark.posix_only("tzset-d17")
def test_timeline_orders_explicit_and_text_dates_the_same_in_every_zone(memory, zone):
    # Explicit naive 00:30 (UTC) is AFTER the date found in the text (midnight UTC) in every zone; before 4.1.3
    # the explicit value was local, so in Europe/Paris it sorted BEFORE the text date.
    server.local_call("memory_add_facts", {"project": "P", "facts": [
        {"text": "Zephyr rollout started on 2026-11-26."},
        {"text": "Zephyr rollout reached staging.", "event_time": "2026-11-26T00:30"}]})
    timeline = server.local_call("memory_timeline", {"project": "P", "query": "zephyr rollout"})
    events = [e for e in timeline.get("timeline", timeline.get("items", timeline.get("events", [])))
              if "Zephyr" in e.get("text", "")]
    assert [e["text"] for e in events] == ["Zephyr rollout started on 2026-11-26.",
                                           "Zephyr rollout reached staging."], (zone, timeline)
    assert "time_notices" not in timeline        # this read carries no naive input


@pytest.mark.posix_only("tzset-d17")
def test_naive_valid_until_bounds_at_time_in_every_zone(memory, zone):
    server.local_call("memory_add_facts", {"project": "P", "facts": [
        {"text": "Synthetic quokka window fact.", "valid_from": "2026-11-25", "valid_until": "2026-11-26T12:00"}]})
    def hits(at):
        found = server.local_call("memory_search", {"project": "P", "query": "synthetic quokka window", "at_time": at})
        return len(found.get("results", found.get("hits", [])))
    assert hits("2026-11-26T11:30Z") == 1 and hits("2026-11-26T12:30Z") == 0, zone


@pytest.mark.posix_only("tzset-d17")
def test_v3_migration_reads_naive_timestamps_in_utc_in_every_zone(tmp_path, zone, monkeypatch):
    import json as _json
    monkeypatch.setenv("MEMORY_WORKSPACE", str(tmp_path))   # the v3 log must resolve under the workspace
    log = tmp_path / "v3.jsonl"
    log.write_text(_json.dumps({"timestamp": "2026-11-26T10:00:00", "project": "p", "summary": None,
                                "messages": [{"role": "user", "content": "naive v3 message"}]}) + "\n")
    with MemoryV4(config=Config(embed_model="hash", data_dir=str(tmp_path / "store"))) as m:
        m.migrate_v3(str(log))
        episode = next(it for it in m.store.all() if it.kind == "episode")
        assert episode.event_time == TEN_UTC, zone


@pytest.mark.posix_only("tzset-d17")
def test_every_date_from_text_format_goes_through_the_single_converter(zone):
    assert parse_absolute_dates("on 26/11/2026") == [MIDNIGHT_UTC]
    assert parse_absolute_dates("on 26 November 2026") == [MIDNIGHT_UTC]
    assert parse_absolute_dates("in November 2026") == [datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp()]
    assert parse_absolute_dates("on 2026-02-30") == []          # invalid date: refused, not shifted
