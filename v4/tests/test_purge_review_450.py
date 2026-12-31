"""4.5.0, Lot 5: the findings of the adversarial review of v1, each as a test that fails on v1 (lexical profile).

The killed copy starts Python sub-processes (marked below); no port, no ML package."""
import base64
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import purge_fixture_450 as fx
from memory_os_v4 import MemoryV4, server
from memory_os_v4 import purge_registry as registry_mod
from memory_os_v4 import purge_rows as rows
from memory_os_v4.ops import purge as purge_mod
from memory_os_v4.ops import sqlite_archive
from memory_os_v4.ops import sqlite_backup as s4
from memory_os_v4.ops import sqlite_recovery as recovery
from memory_os_v4.sqlite_store import MIN_SQLITE
from memory_os_v4.work_state import digest

pytestmark = pytest.mark.skipif(sqlite3.sqlite_version_info < MIN_SQLITE, reason="SQLite runtime too old")
TARGET, OTHER = fx.TARGET, fx.OTHER
SECRET = b"SECRETAAA"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    fx.no_machine_guard(monkeypatch)
    for name in ("MEMORY_V4_OPS_DIR", "MEMORY_V4_WRITE_MODE", "MEMORY_V4_PROJECT_REGISTRY"):
        monkeypatch.delenv(name, raising=False)
    return fx.ops_settings(tmp_path)


def engine_at(settings):
    return MemoryV4(config=fx.config(settings.store_dir))


def seed(settings):
    with engine_at(settings) as engine:
        engine.add_episode("SECRETAAA", project=TARGET, item_id="a")
        engine.add_episode("kept", project=OTHER, item_id="b")


def tool(monkeypatch, engine, name, arguments):
    with monkeypatch.context() as context:
        context.setattr(server, "_engine", engine)
        return server.local_call(name, arguments)


def items(settings):
    return {r[0] for r in fx.query(settings.store_dir / s4.DB, "SELECT id FROM items")}


class Cut(BaseException):
    """A killed process, without starting one: no failure handler runs."""


def cut(settings, label, **selection):
    def fault(point):
        if point == label:
            raise Cut()
    with pytest.raises(Cut):
        fx.apply(settings, fault=fault, **selection)


# ------------------------------------------------------------------------------------------------- B1
def test_already_purged_is_only_said_of_the_same_request_and_an_absent_target(settings):
    seed(settings)
    confirm = fx.preview(settings, project=TARGET)["confirm"]
    assert purge_mod.purge(settings, project=TARGET, apply=True, confirm=confirm)["ok"]

    def again(**selection):
        return purge_mod.purge(settings, apply=True, confirm=confirm, **selection)
    assert again(project=TARGET)["already_purged"] is True
    for selection, code in (({"project": OTHER}, "preview_stale"), ({"item": "b"}, "preview_stale"),
                            ({"item": "unknown"}, "item_not_found"), ({"project": "unknown"}, "project_not_found"),
                            ({"project": TARGET, "exact": True}, None)):
        result = again(**selection)
        if code is None:                         # the same target, spelled otherwise: the same label, nothing left
            assert result["already_purged"]
        else:
            assert (result["ok"], result["code"]) == (False, code), selection
            assert "already_purged" not in result
    assert items(settings) == {"b"}
    with engine_at(settings) as engine:
        engine.add_episode("SECRETAAA again", project=TARGET, item_id="a")          # the same identifier, even
    refilled = again(project=TARGET)
    assert (refilled["ok"], refilled["code"]) == (False, "preview_stale") and fx.holders(settings.store_dir, [SECRET])


def test_already_purged_for_an_item_needs_the_same_include_and_keep(settings):
    seed(settings)
    with engine_at(settings) as engine:
        source = engine.add_episode("source", project=TARGET)
        one, two = (engine.add_facts([{"text": f"fact {n}"}], project=TARGET, parent_ids=[source.id])["added"][0]
                    for n in "ab")
    selection = {"item": one, "include": [two], "keep": [source.id]}
    confirm = fx.preview(settings, **selection)["confirm"]
    assert purge_mod.purge(settings, apply=True, confirm=confirm, **selection)["ok"]
    assert purge_mod.purge(settings, apply=True, confirm=confirm, **selection)["already_purged"]
    for other in ({"item": one}, {"item": one, "include": [two]}, {"item": two, "include": [one], "keep": [source.id]},
                  {"item": one, "include": [two], "keep": ["b"]}):
        assert not purge_mod.purge(settings, apply=True, confirm=confirm, **other)["ok"]


# ------------------------------------------------------------------------------------------------- B2
@pytest.mark.parametrize("how", ["cut_then_used_without_the_gate", "old_copy_put_back_and_used"])
def test_resume_only_erases_what_the_registry_names(settings, tmp_path, how):
    seed(settings)
    with engine_at(settings) as engine:
        engine.blocks.set("state", "SECRETAAA block", project=TARGET)
    if how.startswith("cut"):
        cut(settings, "after_registry", project=TARGET)
    else:
        shutil.copytree(settings.store_dir, tmp_path / "old")
        assert fx.apply(settings, project=TARGET)["ok"]
        shutil.rmtree(settings.store_dir)
        shutil.copytree(tmp_path / "old", settings.store_dir)
    with engine_at(settings) as engine:          # MEMORY_V4_OPS_DIR is not set: no gate (or a 4.4.1 server)
        for number in range(5):
            engine.add_episode(f"LATER WORK {number}", project=TARGET, item_id=f"later-{number}")
        engine.blocks.cas_enabled = False
        engine.blocks.set("state", "LATER BLOCK", project=TARGET)
        engine.blocks.set("other", "LATER BLOCK 2", project=TARGET)
        engine.execute_request("op", json.dumps(["project", TARGET]), {}, "later", lambda: {"ok": True, "note": "LATER"},
                               raw_args_sha256="a" * 64)
    seen = fx.preview(settings, resume=True)
    done = purge_mod.purge(settings, resume=True, apply=True, confirm=seen["confirm"])
    assert done["ok"], done
    assert items(settings) == {"b", *(f"later-{n}" for n in range(5))}
    later = seen["kept_not_in_registry"]
    assert later["items"] == [f"later-{n}" for n in range(5)] and len(later["blocks"]) == 2 and seen["notices"]
    assert later["events"] and len(later["receipts"]) == 1
    assert seen["purges"][0]["will_erase"]["items"] == ["a"] and len(seen["kept_because_changed"]["blocks"]) == 1
    assert done["backup"]["verified"]            # the store had changed: a resume backs it up first
    assert fx.holders(settings.store_dir, [b"SECRETAAA block"]) == ["store.sqlite3"]     # that block changed: kept whole
    with engine_at(settings) as engine:
        assert len(engine.blocks.history("state", project=TARGET)) == 2
        assert engine.blocks.get("state", project=TARGET) == "LATER BLOCK"
        assert engine.requests.records[(json.dumps(["project", TARGET]), "later")]["result"]["note"] == "LATER"
    # What is left in the project is erased by a new purge, with its own backup.
    full = fx.apply(settings, project=TARGET)
    assert full["ok"] and full["backup"]["verified"] and items(settings) == {"b"}
    assert fx.holders(settings.store_dir, [SECRET]) == []


def test_resume_keeps_a_row_that_took_the_identifier_or_the_sequence_of_a_purged_one(settings):
    """A copy from BEFORE the purged rows existed: an item with the same identifier, a block with the same sequence."""
    seed(settings)
    shutil.copytree(settings.store_dir, settings.store_dir.parent / "old")
    with engine_at(settings) as engine:
        engine.add_episode("SECRETAAA two", project=TARGET, item_id="reused")
        engine.blocks.set("state", "SECRETAAA block", project=TARGET)
    assert fx.apply(settings, project=TARGET)["ok"]
    shutil.rmtree(settings.store_dir)
    shutil.copytree(settings.store_dir.parent / "old", settings.store_dir)
    with engine_at(settings) as engine:
        engine.add_episode("another content", project=TARGET, item_id="reused")
        engine.blocks.set("state", "another block", project=TARGET)
    assert fx.apply(settings, resume=True)["ok"]
    assert items(settings) == {"b", "reused"} and fx.holders(settings.store_dir, [SECRET]) == []
    with engine_at(settings) as engine:
        assert engine.blocks.get("state", project=TARGET) == "another block"


# ------------------------------------------------------------------------------------------------- B3
@pytest.mark.parametrize("name", ["added", "facts", "kept", "save", "episodes", "id"])
def test_an_item_named_as_a_word_of_another_project_s_receipt_changes_nothing_there(settings, monkeypatch, name):
    engine = engine_at(settings)
    saved = tool(monkeypatch, engine, "memory_chat_save", fx.save_arguments(OTHER, "kept", "save"))
    tool(monkeypatch, engine, "memory_task_create", {"project": OTHER, "title": f"title {name}", "request_id": "task",
                                                     "evidence": [{"type": "decision", "ref": name}]})
    chosen = tool(monkeypatch, engine, "memory_add_facts", {"project": TARGET, "request_id": "x",
                                                            "facts": [{"text": "SECRETAAA", "item_id": name}]})
    assert chosen["added"] == [name]
    engine.close()
    database = settings.store_dir / s4.DB
    before = fx.project_rows(database, OTHER)
    for selection in ({"item": name}, {"project": TARGET}):
        seen = fx.preview(settings, **selection)
        assert seen["cited_by"]["total"] == 0 and "shared_receipts_emptied" not in seen
    assert fx.apply(settings, project=TARGET)["ok"]
    assert fx.project_rows(database, OTHER) == before and fx.holders(settings.store_dir, [SECRET]) == []
    engine = engine_at(settings)
    try:
        assert tool(monkeypatch, engine, "memory_chat_save", fx.save_arguments(OTHER, "kept", "save")) == saved
    finally:
        engine.close()


def test_a_receipt_of_no_single_project_is_emptied_only_if_it_names_the_item_and_is_announced(settings, monkeypatch):
    seed(settings)
    engine = engine_at(settings)
    for item_id in ("a", "b"):
        assert tool(monkeypatch, engine, "memory_forget", {"project": "*", "item_id": item_id, "request_id": "f" + item_id,
                                                           "reason": "r"})["forgotten"] == [item_id]
    engine.close()
    seen = fx.preview(settings, item="a")
    (announced,) = seen["shared_receipts_emptied"]
    assert fx.apply(settings, item="a")["ok"]
    receipts = {r["request_id"]: r for r in (json.loads(x) for (x,) in fx.query(
        settings.store_dir / s4.DB, "SELECT record_json FROM request_receipts WHERE request_id IN ('fa','fb')"))}
    assert receipts["fa"]["purged"] and receipts["fa"]["sequence"] == announced and receipts["fb"]["result"]["forgotten"] == ["b"]


@pytest.mark.parametrize("victim", ["receipt", "event", "item"])
def test_verification_sees_any_row_of_another_project_even_when_the_plan_contains_it(settings, monkeypatch, victim):
    """The v1 check compared the result with the plan: a plan that was wrong agreed with itself."""
    engine = engine_at(settings)
    tool(monkeypatch, engine, "memory_chat_save", fx.save_arguments(OTHER, "kept", "save"))
    engine.add_episode("SECRETAAA", project=TARGET, item_id="a")
    engine.close()
    database = settings.store_dir / s4.DB
    original, real = fx.inventory(settings), rows.for_project
    scope = json.dumps(["project", OTHER])

    def greedy(con, labels):
        selection = real(con, labels)
        if victim == "receipt":
            selection.receipts |= {r[0] for r in con.execute("SELECT sequence FROM request_receipts WHERE scope=?", (scope,))}
        elif victim == "event":
            selection.events |= {r[0] for r in con.execute("SELECT sequence FROM change_events WHERE project=?",
                                                           ("project:" + OTHER,))}
        else:
            selection.items |= {r[0] for r in con.execute("SELECT id FROM items WHERE project=? AND kind='summary'", (OTHER,))}
        return selection
    monkeypatch.setattr(rows, "for_project", greedy)
    if victim == "item":                          # the owner of the rows, as the registry resolves it, would hide it
        monkeypatch.setattr(rows, "resolve", lambda con, entry, real_resolve=rows.resolve, **more: _owned(
            real_resolve(con, entry, **more)))
    result = fx.apply(settings, project=TARGET)
    assert not result["ok"] and "another project" in result["error"], result
    assert fx.inventory(settings) == original and fx.query(database, "SELECT 1 FROM items WHERE id='a'")


def _owned(selection):
    selection.owners = {TARGET}
    return selection


# ------------------------------------------------------------------------------------------------- B4
WORKER = """
import os, pathlib, signal, sys, threading
sys.path.insert(0, sys.argv[1])
import purge_fixture_450 as fx
from memory_os_v4.ops import purge, sqlite_backup
class NoBudget:
    def __init__(self, settings): pass
    def check(self): pass
sqlite_backup.Budget = NoBudget
point, nth = sys.argv[4].rsplit("#", 1)
seen = 0
def fault(name):
    global seen
    if name == point:
        seen += 1
        if seen == int(nth):
            os.kill(os.getpid(), signal.SIGKILL)
if point == "journal":                       # while SQLite holds the rollback journal of our copy
    def watch():
        stages = pathlib.Path(sys.argv[2]) / "store"
        while not list(stages.glob(".purge-stage-*/*-journal")):
            pass
        os.kill(os.getpid(), signal.SIGKILL)
    threading.Thread(target=watch, daemon=True).start()
if point == "timer":
    threading.Timer(int(nth) / 1000, lambda: os.kill(os.getpid(), signal.SIGKILL)).start()
print(purge.purge(fx.ops_settings(pathlib.Path(sys.argv[2])), project=fx.TARGET, apply=True, confirm=sys.argv[3],
                  fault=fault)["ok"], flush=True)
os._exit(0)
"""


@pytest.mark.skipif(os.name == "nt", reason="SIGKILL")
def test_sigkill_during_a_copy_is_cleaned_and_the_same_command_finishes(settings, tmp_path):
    """Sub-processes. Killed INSIDE the two copies (the backup's and ours), while SQLite holds a rollback journal, and at
    arbitrary instants of the run: whatever is left is recognized, and the same command then succeeds."""
    seed(settings)
    with engine_at(settings) as engine:
        for number in range(60):
            engine.add_episode(os.urandom(25000).hex(), project=OTHER, item_id=f"big-{number}")
    points = ["journal#1", "during_stage_copy#1", "during_stage_copy#2", "backup:before_backup#1", "backup:after_backup#1",
              "backup:before_archive_verify#1", "backup:before_publish#1", "backup:after_publish#1",
              *(f"timer#{ms}" for ms in range(40, 1000, 120))]
    journals = killed = 0
    for number, point in enumerate(points):
        root = tmp_path / f"case-{number}"
        root.mkdir()
        shutil.copytree(settings.store_dir, root / "store")
        case = fx.ops_settings(root)
        before = fx.inventory(case)
        confirm = fx.preview(case, project=TARGET)["confirm"]
        run = subprocess.run([sys.executable, "-B", "-c", WORKER, str(Path(__file__).parent), str(root), confirm, point],
                             capture_output=True, timeout=120)
        assert run.returncode == -signal.SIGKILL or (point.startswith(("timer", "journal")) and run.stdout == b"True\n"), (
            point, run.stderr.decode()[-600:])
        killed += run.returncode != 0
        left = [p.name for stage in case.store_dir.glob(purge_mod.STAGE + "*") for p in stage.iterdir()]
        journals += any(name.endswith("-journal") for name in left)
        if b"True" not in run.stdout and registry_mod.commitment_of(_ro(case)) is None:
            assert fx.inventory(_settled(case)) == before, point
        again = purge_mod.purge(case, project=TARGET, apply=True, confirm=confirm)
        assert again["ok"] and not again.get("clear_copies_left") and not again.get("not_removed"), (point, again)
        assert fx.holders(case.store_dir, [SECRET]) == [] and len(items(case)) == 61, point
        assert fx.holders(case.backup_dir, [SECRET]) == [], point
        assert purge_mod.purge(case, project=TARGET, apply=True, confirm=confirm)["already_purged"], point
        shutil.rmtree(root)
    assert journals >= 2 and killed >= len(points) - 6, (journals, killed)


def _ro(settings):
    return sqlite3.connect(f"file:{settings.store_dir / s4.DB}?mode=ro", uri=True)


def _settled(settings):
    """The live WAL of a killed process, folded as the next opening does."""
    con = sqlite3.connect(settings.store_dir / s4.DB)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()
    return settings


def test_leftovers_are_removed_without_touching_a_foreign_file(settings, tmp_path):
    seed(settings)
    stage = settings.store_dir / (purge_mod.STAGE + "0" * 32)
    mixed = settings.store_dir / (purge_mod.STAGE + "1" * 32)
    foreign = settings.store_dir / (purge_mod.STAGE + "notes")
    work = settings.backup_dir / (purge_mod.BACKUP_WORK + "abcd1234")
    ordinary = settings.backup_dir / "sqlite-s4-ordinary"
    for directory in (stage, mixed, foreign, work / "verify", ordinary):
        directory.mkdir(parents=True, mode=0o700)
    for path in (*(stage / (s4.DB + s) for s in ("", "-wal", "-shm", "-journal")), mixed / s4.DB, mixed / "mine.txt",
                 foreign / s4.DB, work / s4.DB, work / "archive.partial", work / "verify" / s4.DB, ordinary / s4.DB):
        path.write_bytes(SECRET)
    outside = tmp_path / "outside"
    outside.write_bytes(SECRET)
    if os.name != "nt":
        (mixed / (s4.DB + "-wal")).symlink_to(outside)
    seen = fx.preview(settings, project=TARGET)
    assert {str(stage), str(mixed), str(work), str(ordinary)} <= set(seen["clear_copies_left"])
    assert stage.exists()                                    # a preview removes nothing
    done = purge_mod.purge(settings, project=TARGET, apply=True, confirm=seen["confirm"])
    assert done["ok"] and done["interrupted_copies_removed"] == 2 and done["not_removed"] == [str(mixed)]
    assert not stage.exists() and not work.exists() and not (mixed / s4.DB).exists()
    assert (mixed / "mine.txt").read_bytes() == (foreign / s4.DB).read_bytes() == outside.read_bytes() == SECRET
    assert (ordinary / s4.DB).exists() and str(ordinary) in done["clear_copies_left"]


def test_an_archive_of_schema_5_is_purged_too(settings, tmp_path):
    """Tables of schemas 6 to 8 do not exist in it when the registry is read against it."""
    seed(settings)
    target = tmp_path / "restored"
    target.mkdir()
    con = sqlite3.connect(settings.store_dir / s4.DB)
    copy = sqlite3.connect(target / s4.DB)
    con.backup(copy)
    con.close()
    for statement in ("DROP TABLE change_events", "DELETE FROM store_metadata WHERE key='change_journal'", "DROP TABLE task_lookup",
                      "DROP TRIGGER task_lookup_insert", "DROP TRIGGER task_lookup_update", "DROP TABLE task_current",
                      "DROP TABLE task_versions", "DELETE FROM schema_migrations WHERE version>=6", "PRAGMA user_version=5"):
        copy.execute(statement)
    copy.commit()
    copy.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    copy.close()
    old = s4.readonly(target / s4.DB, sealed=True)
    manifest = {"logical_inventory": s4.inventory(old)}
    old.close()
    assert manifest["logical_inventory"]["schema_version"] == 5 and fx.holders(target, [SECRET])
    done = fx.apply(settings, project=TARGET)
    engine = engine_at(settings)
    try:
        result = recovery.prepare_recovery(target / s4.DB, settings.store_dir / s4.DB, manifest,
                                           registry_dir=settings.ops_dir / "purge-registry")
    finally:
        engine.close()
    assert result["purge"]["purge_ids"] == done["purge_ids"] and result["schema_upgrade"]["from"] == 5
    assert fx.holders(target, [SECRET]) == [] and {r[0] for r in fx.query(target / s4.DB, "SELECT id FROM items")} == {"b"}


# ------------------------------------------------------------------------------------------------- B5
@pytest.mark.parametrize("label", ["after_registry", "after_swap", "before_log"])
def test_an_old_copy_never_opens_after_a_purge_whatever_the_cut(settings, tmp_path, monkeypatch, label):
    seed(settings)
    shutil.copytree(settings.store_dir, tmp_path / "old")
    cut(settings, label, project=TARGET)
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    if label != "after_registry":
        with engine_at(settings) as engine:                  # published: the purged store itself opens
            assert set(engine.store.items) == {"b"}
    shutil.rmtree(settings.store_dir)
    shutil.copytree(tmp_path / "old", settings.store_dir)
    with pytest.raises(registry_mod.PurgeRegistryError, match="purge_registry_not_applied"):
        engine_at(settings)
    other = fx.preview(settings, item="b")
    assert other["code"] == "purge_registry_not_applied"     # nor can another purge drop the first one
    (path,) = (settings.ops_dir / "purge-registry").glob("*.json")
    assert len(registry_mod.load(path).entries) == 1
    assert fx.apply(settings, resume=True)["ok"]
    with engine_at(settings) as engine:
        assert set(engine.store.items) == {"b"}


# ------------------------------------------------------------------------------------------------- ETags, cursors
def test_an_etag_from_before_a_purge_never_matches_again(settings, monkeypatch):
    engine = engine_at(settings)

    def block(etag, text, request_id):
        return tool(monkeypatch, engine, "memory_block_compare_and_set", {
            "project": TARGET, "scope": "project", "name": "st", "expected_etag": etag, "text": text, "reason": "r",
            "request_id": request_id})

    def task(request_id):
        return tool(monkeypatch, engine, "memory_task_create", {"project": TARGET, "title": "t", "request_id": request_id,
                                                                "task_id": "0" * 8 + "-0000-4000-8000-" + "0" * 12})
    old, old_task = block(None, "v1", "b1"), task("t1")
    identity = engine.store.meta["store_instance_id"]
    # Never purged: the ETag is, byte for byte, the one of 4.4.1.
    assert old["etag"] == "w1:" + identity + ":" + digest([identity, TARGET, "block:st", 1])
    engine.add_episode("z", project=TARGET)
    engine.close()
    assert fx.apply(settings, project=TARGET)["ok"]
    engine = engine_at(settings)
    try:
        new, new_task = block(None, "the work of another agent", "b2"), task("t2")
        assert new["ok"] and new["revision"] == old["revision"] and new["etag"] != old["etag"]
        late = block(old["etag"], "written over it", "b3")
        assert (late["ok"], late["code"], late["current_etag"]) == (False, "revision_conflict", new["etag"])
        assert new_task["revision"] == old_task["revision"] and new_task["etag"] != old_task["etag"]
        update = {"project": TARGET, "task_id": new_task["task_id"], "patch": {"title": "over it"}, "reason": "r"}
        stale = tool(monkeypatch, engine, "memory_task_update", {**update, "expected_etag": old_task["etag"], "request_id": "u1"})
        assert stale["code"] == "revision_conflict"
        assert tool(monkeypatch, engine, "memory_task_update", {**update, "expected_etag": new_task["etag"],
                                                                "request_id": "u2"})["ok"]
        read = tool(monkeypatch, engine, "memory_block_get", {"project": TARGET, "name": "st"})
        assert read["etags"]["st"] == new["etag"] and block(new["etag"], "v3", "b4")["ok"]
    finally:
        engine.close()


def test_two_copies_resumed_from_the_same_registry_do_not_share_an_etag(settings, tmp_path):
    seed(settings)
    shutil.copytree(settings.store_dir, tmp_path / "old")
    assert fx.apply(settings, project=TARGET)["ok"]
    con = _ro(settings)
    first = registry_mod.commitment_of(con)
    con.close()
    shutil.rmtree(settings.store_dir)
    shutil.copytree(tmp_path / "old", settings.store_dir)
    assert fx.apply(settings, resume=True)["ok"]
    con = _ro(settings)
    second = registry_mod.commitment_of(con)
    con.close()
    assert first["head"] == second["head"] and first["epoch"] != second["epoch"]


def test_a_task_cursor_from_before_a_purge_is_stale_and_others_stay_valid(settings, monkeypatch):
    engine = engine_at(settings)

    def make(project, number):
        return tool(monkeypatch, engine, "memory_task_create", {"project": project, "title": f"{project} {number}",
                                                                "request_id": f"{project}{number}"})

    def listing(cursor=None):
        return tool(monkeypatch, engine, "memory_task_list", {"project": TARGET, "limit": 1, "cursor": cursor})
    for number in range(3):
        make(TARGET, number)
    plain = listing()
    assert json.loads(base64.urlsafe_b64decode(plain["cursor"])).keys() >= {"cut", "store"}
    assert "purge" not in json.loads(base64.urlsafe_b64decode(plain["cursor"]))
    changes = tool(monkeypatch, engine, "memory_timeline", {"project": OTHER, "view": "changes", "limit": 1})
    engine.close()
    assert fx.apply(settings, project=TARGET)["ok"]
    engine = engine_at(settings)
    try:
        for number in range(3):
            make(TARGET, 10 + number)            # the same row numbers as before the purge
        assert listing(plain["cursor"])["code"] == "cursor_stale"
        assert listing(listing()["cursor"])["ok"]
        if changes.get("next_cursor"):           # sequences are never reused: an old change cursor only moves forward
            later = tool(monkeypatch, engine, "memory_timeline", {"project": OTHER, "view": "changes",
                                                                  "since_cursor": changes["next_cursor"]})
            assert later["ok"] and "purged_changes_removed" in later["notices"]
    finally:
        engine.close()


# ------------------------------------------------------------------------------------------------- the report
def test_the_report_of_a_project_says_what_stays(settings, monkeypatch):
    engine = engine_at(settings)
    engine.add_episode("Le code d'Élodie est Zébulon9", project=TARGET)
    copy = engine.add_episode("note : LE CODE D'ELODIE   EST ZEBULON9, voilà", project=OTHER)
    assert tool(monkeypatch, engine, "memory_block_compare_and_set", {
        "project": OTHER, "scope": "global", "name": "g", "expected_etag": None, "reason": "r", "request_id": "g",
        "text": "Le code d'Élodie est Zébulon9"})["ok"]
    engine.close()
    seen = fx.preview(settings, project=TARGET)
    found = seen["same_text_elsewhere"]["identifiers"]
    assert f"item:{copy.id}" in found and any(i.startswith("block:") for i in found)
    assert any("STAYS" in notice for notice in seen["notices"])
    done = purge_mod.purge(settings, project=TARGET, apply=True, confirm=seen["confirm"])
    assert done["same_text_elsewhere"] == seen["same_text_elsewhere"] and any("STAYS" in n for n in done["notices"])


def test_the_same_text_is_found_among_many_texts_too(settings):
    with engine_at(settings) as engine:
        for number in range(80):
            engine.add_episode(f"secret phrase {number} end", project=TARGET)
        copy = engine.add_episode("(«Secret  phrase 41 end»)", project=OTHER)
        engine.add_episode("secret phrase 999 end", project=OTHER)
    assert fx.preview(settings, project=TARGET)["same_text_elsewhere"] == {"total": 1, "identifiers": [f"item:{copy.id}"]}


def test_aliases_are_never_left_out_without_a_word(settings, tmp_path, monkeypatch):
    with engine_at(settings) as engine:
        engine.add_episode("SECRETAAA", project="old-name")
        engine.add_episode("SECRETAAA 2", project="prj_x")
    assert fx.preview(settings, project="prj_x")["code"] == "project_registry_required"
    assert any("NOT purged" in n for n in fx.preview(settings, project="old-name")["notices"])
    exact = fx.preview(settings, project="prj_x", exact=True)
    assert exact["ok"] and exact["project_labels"] == ["prj_x"] and "exact" in exact["notices"][0]


def test_a_failed_backup_leaves_no_clear_copy(settings, monkeypatch):
    seed(settings)
    real = sqlite_archive.build
    monkeypatch.setattr(sqlite_archive, "build", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "full")))
    result = fx.apply(settings, project=TARGET)
    assert result["code"] == "backup_required" and result["clear_copies_left"] == []
    assert fx.holders(settings.backup_dir, [SECRET]) == [] and fx.holders(settings.ops_dir, [SECRET]) == []
    monkeypatch.setattr(sqlite_archive, "build", real)
    assert fx.apply(settings, project=TARGET)["ok"]


def test_a_confirmation_only_comes_from_a_preview(settings):
    seed(settings)
    result = purge_mod.purge(settings, project=TARGET, apply=True, confirm="0" * 64)
    confirm = fx.preview(settings, project=TARGET)["confirm"]
    assert result["code"] == "preview_stale" and confirm not in json.dumps(result)


def test_the_sources_of_a_summary_are_announced(settings, monkeypatch):
    engine = engine_at(settings)
    saved = tool(monkeypatch, engine, "memory_chat_save", {
        "project_label": TARGET, "request_id": "c", "summary": "short", "facts": [],
        "messages": [{"role": "user", "content": f"important message {n}"} for n in range(6)]})
    engine.close()
    seen = fx.preview(settings, item=saved["summary_id"])
    assert len(seen["closure"]) == 7 and any("the 6 message(s)" in notice for notice in seen["notices"])


def test_every_read_and_a_restore_survive_dangling_references(settings, monkeypatch):
    """The successor of a corrected fact is purged: the closed fact, a task and a summary then point to nothing."""
    engine = engine_at(settings)
    with monkeypatch.context() as context:
        context.setattr(server, "_engine", engine)
        ids = fx.fill(TARGET, "value")
    engine.close()
    assert fx.apply(settings, item=ids["fix"]["added"][0])["ok"]
    old = ids["save"]["facts"]["added"][0]
    engine = engine_at(settings)
    try:
        for name, arguments in (
                ("memory_search", {"query": "fact value"}), ("memory_get_context", {"query": "value"}),
                ("memory_session_brief", {}), ("memory_status", {}), ("memory_list_documents", {}),
                ("memory_timeline", {"query": "value"}), ("memory_timeline", {"view": "changes"}),
                ("memory_search_occurrences", {"keyword": "value"}), ("memory_task_list", {}),
                ("memory_task_get", {"task_id": ids["task"], "include_history": True}),
                ("memory_forget", {"item_id": old, "request_id": "c3", "reason": "r"})):
            result = tool(monkeypatch, engine, name, {"project": TARGET, **arguments})
            assert "error" not in result and result.get("ok") is not False, (name, result)
        assert engine.store.check_integrity() and engine.requests.check_integrity()
        saved = s4.backup(settings, apply=True)
        drill = s4.restore_drill(settings, settings.backup_dir / saved["archive"], apply=True, reconcile=True)
        assert drill["ok"], drill["error"]
    finally:
        engine.close()


# ------------------------------------------------------------------------------------------------- the registry, the file
def test_a_damaged_registry_of_another_store_does_not_stop_this_one(settings, monkeypatch):
    seed(settings)
    root = settings.ops_dir / "purge-registry"
    root.mkdir(parents=True, mode=0o700)
    (root / ("a" * 32 + ".json")).write_text("{}")
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    with engine_at(settings) as engine:
        identity = engine.store.meta["store_instance_id"]
    for name, content in ((f"{identity}-{'c' * 32}", ""), ("b" * 32, '{"format":"x","lineage":["' + identity)):     # ours: emptied, truncated
        (root / f"{name}.json").write_text(content)
        with pytest.raises(registry_mod.PurgeRegistryError, match="damaged"):
            engine_at(settings)
        (root / f"{name}.json").unlink()
    assert fx.apply(settings, project=TARGET)["ok"] and len(list(root.glob(f"{identity}-*.json"))) == 1


def test_the_registry_directory_and_its_parent_are_synced(settings, monkeypatch):
    seed(settings)
    synced, real, points = [], registry_mod._winfs.sync_dir, {}
    monkeypatch.setattr(registry_mod._winfs, "sync_dir", lambda path, **more: (synced.append(Path(path)), real(path, **more))[1])
    assert fx.apply(settings, project=TARGET, fault=lambda point: points.setdefault(point, len(synced)))["ok"]
    written = synced[points["before_registry_replace"]:points["after_registry"]]
    assert written == [settings.ops_dir / "purge-registry", settings.ops_dir]             # before the publication
    assert synced[points["after_registry"]:points["after_swap"]] == [settings.store_dir]


def test_a_write_without_the_lease_is_seen_before_the_publication(settings):
    seed(settings)

    def fault(point):
        if point == "after_stage_verify":
            con = sqlite3.connect(settings.store_dir / s4.DB)
            con.execute("INSERT INTO store_metadata VALUES('foreign','{}')")
            con.commit()
            con.close()
    result = fx.apply(settings, project=TARGET, fault=fault)
    assert (result["code"], result["store_modified"]) == ("store_in_use", False)
    assert fx.query(settings.store_dir / s4.DB, "SELECT count(*) FROM store_metadata WHERE key='foreign'") == [(1,)]


@pytest.mark.skipif(os.name == "nt", reason="POSIX owner and modes")
def test_the_rights_are_kept_and_another_user_is_refused(settings, monkeypatch):
    seed(settings)
    database = settings.store_dir / s4.DB
    os.chmod(database, 0o640)
    seen = fx.preview(settings, project=TARGET)
    with monkeypatch.context() as context:
        context.setattr(purge_mod.os, "geteuid", lambda: 0 if os.getuid() else 1)
        assert purge_mod.purge(settings, project=TARGET, apply=True, confirm=seen["confirm"])["code"] == "not_store_owner"
    assert purge_mod.purge(settings, project=TARGET, apply=True, confirm=seen["confirm"])["ok"]
    assert database.stat().st_mode & 0o777 == 0o640


def test_a_full_volume_is_refused_before_the_copy_for_a_resume_too(settings, monkeypatch):
    seed(settings)
    cut(settings, "after_registry", project=TARGET)
    monkeypatch.setattr(purge_mod._winfs, "free_bytes", lambda path: 1024)
    result = fx.apply(settings, resume=True)
    assert "backup" not in result and result["code"] == "storage_margin_insufficient" and not list(settings.store_dir.glob(purge_mod.STAGE + "*"))


def test_every_limit_is_in_the_report(settings):
    seed(settings)
    text = " ".join(fx.preview(settings, project=TARGET)["limits"])
    for word in ("7 daily", "SSD", "APFS", "Time Machine", "Markdown", "JSONL", "request_id", "project label", "reason",
                 "relay journals", "MEMORY_V4_OPS_DIR", "earlier state", "source", "digest of the corrected record",
                 "with --item", "migration.json", "salt", "v3ep-"):
        assert word in text, word
