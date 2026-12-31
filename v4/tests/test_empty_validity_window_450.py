"""4.5.0, Lot 1: a call that gives a fact an end at or before its start is refused (``empty_validity_window``).

Such a fact was stored, then valid at no time (``[valid_from, valid_until)`` is empty): in no brief, in no answer for a
date. A past end given without any start is such a window too: by the schema, the start is then now. The refusal comes after the lookup of the receipt (a request accepted by 4.4.1 still replays) and before any write, on
SQLite and on JSONL; its text is fixed. Only the CALL is judged: windows closed by the engine itself are never empty,
and stores, migrations and restorations that already hold such facts are read as before.

Lexical engine, SQLite (every cell); ``test_empty_validity_window_jsonl_450`` runs the same tests on JSONL, which needs
the semantic profile.
"""
import hashlib
import json
import time
from datetime import datetime, timezone

import pytest

from memory_os_v4 import Config, MemoryV4, extract, server
from memory_os_v4.extract import normalize_client_facts
from memory_os_v4.fact_updates import EMPTY_WINDOW, refuse_empty_windows
from memory_os_v4.store import MemoryItem
from memory_os_v4.temporal import is_valid_at

CANARY = "Canary7391"
DAY = 86400.0


def engine(root, backend):
    if backend == "sqlite_s1":
        return MemoryV4(config=Config.lexical(data_dir=str(root), maintenance_mode="apply"))
    return MemoryV4(config=Config(data_dir=str(root), embed_model="hash", hash_dim=16, store_backend="jsonl",
                                  maintenance_mode="apply"))


@pytest.fixture
def backend():
    return "sqlite_s1"


@pytest.fixture
def m(backend, tmp_path, monkeypatch):
    e = engine(tmp_path / "store", backend)
    monkeypatch.setattr(server, "_engine", e)
    monkeypatch.setattr(server, "get_engine", lambda **kwargs: e)
    yield e
    e.close()


def state(e):
    receipts = {key: record["state"] for key, record in e.requests.records.items()}
    journal = e.data_dir / "requests.jsonl"
    return [item.to_dict() for item in e.store.all(True)], receipts, journal.read_bytes() if journal.exists() else b""


def times(item):
    return item.text, item.event_time, item.valid_from, item.valid_until, item.invalidated_by, item.deleted


def add(fact, request_id=None, tool="memory_add_facts", **extra):
    if tool == "memory_chat_save":
        args = {"messages": [{"role": "user", "content": "Hello."}], "project_label": "p", "facts": [fact], **extra}
    else:
        args = {"facts": [fact], "project": "p", **extra}
    return server.local_call(tool, {**args, **({"request_id": request_id} if request_id else {})})


def refusal(*indexes):
    return {"ok": False, "code": "empty_validity_window", "error": EMPTY_WINDOW, "outcome": "not_started",
            "fact_indexes": list(indexes)}


EMPTY = {
    "end-before-start": {"valid_from": "2026-03-02", "valid_until": "2026-03-01"},
    "end-equals-start": {"valid_from": "2026-03-02T10:00:00Z", "valid_until": "2026-03-02T11:00:00+01:00"},
    "same-day": {"event_time": "2026-03-02", "valid_until": "2026-03-02"},                # both are midnight UTC
    "day-before-an-instant-of-it": {"event_time": "2026-03-02T10:00:00Z", "valid_until": "2026-03-02"},
    "start-is-the-event-time": {"event_time": "2026-03-02", "valid_until": "2026-02-01"},
    "a-date-of-the-text-does-not-help": {"text": CANARY + " was deployed on 2026-03-02.", "valid_until": "2026-03-01"},
    "start-is-now": {"valid_until": "2020-01-01"},
    "procedure": {"kind": "procedure", "event_time": "2026-03-02", "valid_until": "2026-03-02"},
    "with-an-identity": {"event_time": "2026-03-02", "valid_until": "2026-03-02",
                         "identity": {"subject_id": "s", "predicate": "p", "cardinality": "single"}},
}


@pytest.mark.parametrize("tool", ["memory_add_facts", "memory_chat_save"])
@pytest.mark.parametrize("case", sorted(EMPTY))
def test_an_empty_window_is_refused_before_any_write_and_the_request_id_stays_free(m, caplog, tool, case):
    add({"text": "A clean seed."}, "seed")
    before = state(m)
    fact = {"text": CANARY + " runs.", **EMPTY[case]}
    result = add(fact, "r1", tool)
    assert result == refusal(0) and state(m) == before                 # neither the messages nor a pending receipt
    assert CANARY not in json.dumps(result) + caplog.text and "2026-03" not in json.dumps(result)
    assert add(fact, None, tool) == refusal(0) and state(m) == before  # without a request_id too
    corrected = add({**fact, "valid_until": "2030-01-01"}, "r1", tool)
    assert corrected.get("ok") is not False and len((corrected.get("facts") or corrected)["added"]) == 1
    assert corrected != refusal(0) and add({**fact, "valid_until": "2030-01-01"}, "r1", tool) == corrected


UNTIL = [("L'offre Acme est valable jusqu'au 2027-01-31.", "2027-01-31"),
         ("The staging certificate expires on 2027-03-01.", "2027-03-01"),
         ("Le gel du code dure jusqu'au 2027-02-15 au soir.", "2027-02-15"),
         ("The trial ends on 31/01/2027.", "2027-01-31"), ("Budget closed after 31 January 2027.", "2027-01-31")]


@pytest.fixture
def in_december_2026(monkeypatch):
    """The sentences say "until 2027": the suite must not turn red in 2027."""
    real, shift = time.time, 1797500000.0 - time.time()                    # 2026-12-17
    monkeypatch.setattr(time, "time", lambda: real() + shift)


@pytest.mark.parametrize("text,until", UNTIL)
@pytest.mark.parametrize("tool", ["memory_add_facts", "memory_chat_save"])
def test_the_end_written_in_the_text_is_never_taken_for_the_start(m, in_december_2026, tool, text, until):
    """B1 of the internal review: the date GUESSED in "valid until 2027-01-31" was the start, hence an empty window."""
    extra = {"event_time": "2026-12-17"} if tool == "memory_chat_save" else {}
    result = add({"text": text, "valid_until": until}, "b1", tool, **extra)
    (item_id,) = (result.get("facts") or result)["added"]
    item = m.store.get(item_id)
    assert item.valid_from == item.event_time and item.valid_until == server.parse_iso(until)
    assert item.valid_from == server.parse_iso("2026-12-17") if extra else abs(item.valid_from - time.time()) < 60
    assert "date_from_text" not in item.tags and is_valid_at(item, item.valid_from)
    assert add({"text": text, "valid_until": until}, "b1", tool, **extra) == result
    # The same sentence once the date is past: no start saves it, and the refusal says what to give.
    assert add({"text": text, "valid_until": "2026-12-01"}, "b2", tool, **extra) == refusal(0)


# Round 1 of Codex: what normalize_client_facts stores as no start (None): empty, blank, unreadable.
NO_START = ["", " ", "\t \n", "soon", "2099-13-45", "31/01/2099 maybe"]


@pytest.mark.parametrize("valid_from", NO_START)
@pytest.mark.parametrize("tool", ["memory_add_facts", "memory_chat_save"])
def test_a_blank_or_unreadable_start_is_no_start_for_the_guess(m, tool, valid_from):
    """The guess looked at the RAW valid_from, while the write reads "" as no start: the date of the text was kept as
    the start and refused the call on its own. The same call without the field passes, and stores the same dates."""
    text = "Valable jusqu\u2019au 2099-01-31."
    blank = {"text": text, "valid_from": valid_from, "valid_until": "2099-01-31"}
    assert normalize_client_facts([blank]) == normalize_client_facts([{"text": text, "valid_until": "2099-01-31"}])
    refuse_empty_windows([blank])                                            # nothing raised
    result = add(blank, "blank", tool)
    (item_id,) = (result.get("facts") or result)["added"]
    item = m.store.get(item_id)
    assert item.valid_until == server.parse_iso("2099-01-31") and item.valid_from == item.event_time
    assert abs(item.valid_from - time.time()) < 60 and "date_from_text" not in item.tags
    assert is_valid_at(item, item.valid_from) and add(blank, "blank", tool) == result
    assert add({**blank, "valid_until": "2020-01-01"}, "past", tool) == refusal(0)     # a past end is still refused


def test_a_guessed_date_is_left_out_only_when_it_would_empty_the_window(monkeypatch):
    """What is stored for every other fact is what 4.4.1 stored: the same calls without the new condition."""
    import random
    rng = random.Random(451)
    dates = [None, None, "2019-03-01", "2026-03-01", "2026-03-02", "2026-03-02T10:00:00Z", "2027-01-31",
             "2030-05-05T12:00:00+02:00", "", " ", "soon"]
    texts = ["Plain text.", "Deployed on 2026-03-02.", "Valid until 2027-01-31.", "From 2026-03-01 to 2027-01-31.",
             "Le 2 mars 2026 au soir.", "Expire le 31/01/2027.", "In March 2026, v2."]
    facts = [{"text": rng.choice(texts), **{key: value for key in ("event_time", "valid_from", "valid_until")
                                            if (value := rng.choice(dates)) is not None}} for _ in range(5000)]
    new = normalize_client_facts(facts)
    with monkeypatch.context() as old_code:
        old_code.setattr(extract, "empty_window", lambda start, end: False)
        old = normalize_client_facts(facts)
    changed = 0
    for fact, before, after in zip(facts, old, new):
        guessed = "date_from_text" in before["tags"]
        if guessed and before["valid_from"] is None and before["valid_until"] is not None \
                and before["valid_until"] <= before["event_time"]:
            assert after == {**before, "event_time": None, "tags": []}, fact
            changed += 1
        else:
            assert after == before, fact
    assert 50 < changed < 500


def test_a_window_is_judged_at_one_instant_even_if_the_write_is_slow(m, monkeypatch):
    """Internal review: on JSONL the fact was judged again after the messages were stored, at a later "now"."""
    real, late = time.time, [0.0]
    monkeypatch.setattr(time, "time", lambda: real() + late[0])
    store_messages = m.add_episodes_bulk

    def slow(specs):
        late[0] = 3600.0
        return store_messages(specs)
    monkeypatch.setattr(m, "add_episodes_bulk", slow)
    end = datetime.fromtimestamp(real() + 60, timezone.utc).isoformat()
    saved = add({"text": "Valid for one more minute.", "valid_until": end}, "slow", "memory_chat_save")
    (item_id,) = saved["facts"]["added"]
    item = m.store.get(item_id)
    assert 0 < item.valid_until - item.valid_from <= 60 + 1e-5 and late[0] and m._call_now is None
    assert {record["state"] for record in m.requests.records.values()} == {"complete"}


def test_every_empty_window_of_a_batch_is_named_and_nothing_of_it_is_stored(m):
    good = {"text": "Valid in March.", "valid_from": "2026-03-01", "valid_until": "2026-04-01"}
    bad = {"text": "Never valid.", **EMPTY["same-day"]}
    before = state(m)
    result = server.local_call("memory_add_facts", {"facts": [good, bad, good, bad], "project": "p", "request_id": "b"})
    assert result == refusal(1, 3) and state(m) == before


def test_the_event_time_of_the_chat_is_the_default_start(m):
    fact = {"text": "Valid until March.", "valid_until": "2026-03-01"}
    assert add(fact, "c1", "memory_chat_save", event_time="2026-03-01") == refusal(0)
    saved = add(fact, "c1", "memory_chat_save", event_time="2026-02-28")
    (item,) = [m.store.get(i) for i in saved["facts"]["added"]]
    assert item.valid_until - item.valid_from == DAY


@pytest.mark.parametrize("window", [
    {"event_time": "2026-03-02", "valid_until": "2026-03-03"},                             # one whole day
    {"valid_from": "2026-03-02T10:00:00Z", "valid_until": "2026-03-02T10:00:01Z"},
    {"event_time": "2026-03-05", "valid_from": "2026-03-01", "valid_until": "2026-03-04"},  # valid_from comes first
    {"event_time": "2026-03-02"}, {"valid_until": "2099-01-01"},
])
def test_legitimate_windows_are_stored_as_before(m, window):
    (item_id,) = add({"text": "A fact with a window.", **window})["added"]
    item = m.store.get(item_id)
    assert is_valid_at(item, item.valid_from)


def test_a_request_accepted_before_the_rule_still_replays(m, monkeypatch):
    """4.4.1 stored such a fact (it had neither identity nor replacement): the receipt answers, the rule does not."""
    from memory_os_v4 import fact_updates, memory
    fact = {"text": "Never valid, accepted by 4.4.1.", **EMPTY["same-day"]}
    with monkeypatch.context() as old:
        old.setattr(fact_updates, "refuse_empty_windows", lambda *a, **k: None)
        old.setattr(memory, "refuse_empty_windows", lambda *a, **k: None)
        old.setattr(fact_updates, "empty_window", lambda *a: False)
        accepted = add(fact, "old")
    assert len(accepted["added"]) == 1
    before = state(m)
    assert add(fact, "old") == accepted and state(m) == before
    assert add({**fact, "text": "Other."}, "old")["ok"] is False       # a conflict, as before, not the new code
    assert "already used" in add({**fact, "text": "Other."}, "old")["error"]
    assert add(fact, "new") == refusal(0)


def test_a_correction_of_the_same_date_never_creates_an_empty_window(m):
    """Studied, unchanged: ``replaces`` at the date of its target is refused, not stored with an empty window, and two
    single-valued states of one date coexist."""
    (old,) = add({"text": "The port is 8000.", "event_time": "2026-03-02"})["added"]
    same = add({"text": "The port is 9000.", "event_time": "2026-03-02", "replaces": [old]})
    assert same["ok"] is False and "strictly after" in same["error"] and "code" not in same
    assert m.store.get(old).valid_until is None
    (new,) = add({"text": "The port is 9000.", "event_time": "2026-03-02T00:00:01Z", "replaces": [old]})["added"]
    assert m.store.get(old).valid_until == m.store.get(new).valid_from > m.store.get(old).valid_from
    identity = {"subject_id": "s", "predicate": "port", "cardinality": "single"}
    pair = [add({"text": f"Port {n}.", "event_time": "2026-03-02", "identity": identity})["added"][0] for n in (1, 2)]
    assert [m.store.get(i).valid_until for i in pair] == [None, None]


def test_a_store_that_already_holds_such_a_fact_opens_is_consolidated_and_is_not_rewritten(backend, tmp_path,
                                                                                           monkeypatch):
    root = tmp_path / "store"
    with engine(root, backend) as e:
        monkeypatch.setattr(server, "_engine", e)
        monkeypatch.setattr(server, "get_engine", lambda **kwargs: e)
        bad = MemoryItem(id="bad", kind="fact", text="Never valid.", project="p", event_time=200.0, valid_from=200.0,
                         valid_until=100.0)
        if backend == "sqlite_s1":
            with e.store.transaction():
                e.store.append(bad)
        else:
            e.store.append(bad)
        record = times(e.store.get("bad"))
        assert add({"text": "Another fact."})["added"]
        assert e.consolidate(dry_run=False)["superseded"] == 0
    with engine(root, backend) as e:
        assert times(e.store.get("bad")) == record == ("Never valid.", 200.0, 200.0, 100.0, None, False)


def test_memory_migrate_v3_is_not_concerned(m, tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_WORKSPACE", str(tmp_path))
    log = tmp_path / "v3.jsonl"
    rows = [{"timestamp": "2020-01-01T00:00:00", "project": "p", "summary": "Old summary until 2019-01-01.",
             "valid_from": "2020-01-02", "valid_until": "2020-01-01",
             "messages": [{"role": "user", "content": "Old message."}]}]
    log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    digest = hashlib.sha256(log.read_bytes()).hexdigest()
    result = m.migrate_v3(str(log), expected_sha256=digest)
    assert result == {"episodes": 1, "summaries": 1, "skipped": 0}
    assert all(item.valid_until is None for item in m.store.all(True))


def test_a_controlled_preview_and_its_apply_give_the_same_code(tmp_path, monkeypatch):
    with engine(tmp_path / "store", "sqlite_s1") as e:
        monkeypatch.setattr(server, "_engine", e)
        fact = {"text": CANARY + " runs.", "identity": {"subject_id": "s", "predicate": "p", "cardinality": "single"},
                **EMPTY["same-day"]}
        for tool in ("memory_add_facts", "memory_chat_save"):
            assert add(fact, tool=tool, mode="preview") == refusal(0)
            assert add(fact, "a", tool, mode="apply") == refusal(0)
            ends = {"text": UNTIL[0][0], "valid_until": "2099-01-31", "identity": fact["identity"]}
            ends["text"] = ends["text"].replace("2027", "2099")
            plan = add(ends, tool=tool, mode="preview")
            assert plan["ok"] is True and plan["prepared_facts"][0]["valid_from"] < "2099"
        assert state(e) == ([], {}, b"")


def test_the_rule_of_the_engine_itself(m):
    """Without the server (Python API): the whole batch is judged before the first write."""
    before = state(m)
    with pytest.raises(ValueError, match="later than valid_from") as caught:
        m.add_facts([{"text": "Good."}, {"text": "Bad.", "event_time": 200, "valid_until": 200}], project="p")
    assert caught.value.code == "empty_validity_window" and caught.value.details == {"fact_indexes": [1]}
    assert state(m)[0] == before[0]
    refuse_empty_windows([{"text": "x", "valid_until": 11}], event_time=10)
    with pytest.raises(ValueError):
        refuse_empty_windows([{"text": "x", "valid_until": 11}], now=12)
    refuse_empty_windows([{"text": "x", "valid_until": time.time() + 60}])
