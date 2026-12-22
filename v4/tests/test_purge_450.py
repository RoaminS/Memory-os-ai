"""4.5.0, Lot 5: ``memory-os-admin purge``, lexical profile: no ML package, no port, no process started."""
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import sys

import pytest

import purge_fixture_450 as fx
from memory_os_v4 import MemoryV4, server
from memory_os_v4 import purge_registry as registry_mod
from memory_os_v4.idempotency import RequestJournal, RequestPurgedError
from memory_os_v4.ops import cli
from memory_os_v4.ops import purge as purge_mod
from memory_os_v4.ops import sqlite_backup as s4
from memory_os_v4.ops import sqlite_recovery as recovery
from memory_os_v4.ops.backup import BackupError, load_key
from memory_os_v4.sqlite_store import MIN_SQLITE
from memory_os_v4.writer_lock import WriterLock

pytestmark = pytest.mark.skipif(sqlite3.sqlite_version_info < MIN_SQLITE, reason="SQLite runtime too old")
MARK, TARGET, OTHER = fx.MARK, fx.TARGET, fx.OTHER


@pytest.fixture
def store(tmp_path, monkeypatch):
    fx.no_machine_guard(monkeypatch)
    for name in ("MEMORY_V4_OPS_DIR", "MEMORY_V4_WRITE_MODE", "MEMORY_V4_PROJECT_REGISTRY"):
        monkeypatch.delenv(name, raising=False)
    return fx.build(tmp_path, monkeypatch)


def registry_file(settings):
    (path,) = (settings.ops_dir / "purge-registry").glob("*.json")
    return path


# ------------------------------------------------------------------------------------------------- acceptance
def test_project_marker_leaves_every_support_and_the_other_project_is_identical(store):
    fx.check_project_purge(store[0], vectors=False)


def test_an_older_archive_comes_back_without_the_marker(store, tmp_path):
    fx.check_older_archive(store[0], tmp_path, vectors=False)


def test_purged_request_ids_are_refused_and_status_is_honest(store, monkeypatch):
    settings, ids = store
    arguments = fx.save_arguments(TARGET, MARK, "save")
    assert fx.apply(settings, project=TARGET)["ok"]
    engine = MemoryV4(config=fx.config(settings.store_dir))
    monkeypatch.setattr(server, "_engine", engine)
    try:
        rows = engine.store._connection.execute("SELECT count(*) FROM item_versions").fetchone()
        refused = server.local_call("memory_chat_save", arguments)
        assert (refused["ok"], refused["code"], refused["outcome"]) == (False, "request_purged", "not_started")
        other = server.local_call("memory_chat_save", {**arguments, "summary": "another payload"})
        assert other["code"] == "request_purged"
        assert engine.store._connection.execute("SELECT count(*) FROM item_versions").fetchone() == rows
        before = server.local_call("memory_request_status", {"operation": "memory_chat_save", "arguments": arguments})
        status = server.local_call("memory_request_status", {"request_id": "save", **{
            k: before[k] for k in ("scope", "operation", "raw_args_sha256", "store_instance_id")}})
        assert (status["status"], status["replay_permitted"]) == ("purged", False) and "result" not in status
        # The other project still replays its own receipt, and the store works: its indexes follow.
        replay = server.local_call("memory_chat_save", fx.save_arguments(OTHER, "kept", "save"))
        assert replay == ids[OTHER]["save"]
        assert engine.search("message kept", project=OTHER) and not engine.search("message", project=TARGET)
        assert fx.call("memory_chat_save", {**arguments, "request_id": "new", "summary": "new", "facts": [],
                                            "messages": [{"role": "user", "content": "new"}]})["episodes"] == 1
        changes = server.local_call("memory_timeline", {"project": OTHER, "view": "changes", "entity": "x"})
        assert changes.get("ok") is False or "purged_changes_removed" in changes["notices"]
    finally:
        engine.close()


def test_recovery_admits_only_what_the_registry_names(store, tmp_path):
    """The strict rule stays for everything else: one more row removed by hand in the authority is refused."""
    settings, ids = store
    with MemoryV4(config=fx.config(settings.store_dir)) as engine:
        engine.add_episode("kept too", project=OTHER, item_id="other-item")
    done = fx.apply(settings, project=TARGET)
    con = sqlite3.connect(settings.store_dir / s4.DB, isolation_level=None)
    triggers = con.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'").fetchall()
    con.execute("PRAGMA foreign_keys=OFF")
    con.execute("BEGIN")
    for name, _ in triggers:
        con.execute(f'DROP TRIGGER "{name}"')
    con.execute("DELETE FROM items WHERE id='other-item'")
    con.execute("DELETE FROM item_versions WHERE item_id='other-item'")
    for _, sql in triggers:
        con.execute(sql)
    con.execute("COMMIT")
    con.close()
    engine = MemoryV4(config=fx.config(settings.store_dir))
    try:
        drill = s4.restore_drill(settings, settings.backup_dir / done["backup"]["archive"], apply=True, reconcile=True)
    finally:
        engine.close()
    assert not drill["ok"] and "immutable snapshot history" in drill["error"]


@pytest.mark.parametrize("damage", ["absent", "altered", "truncated", "empty_directory"])
def test_recovery_refuses_a_missing_or_altered_registry(store, tmp_path, damage):
    settings, _ = store
    done = fx.apply(settings, project=TARGET)
    path = registry_file(settings)
    if damage == "absent":
        path.unlink()
    elif damage == "empty_directory":
        shutil.rmtree(path.parent)
    elif damage == "altered":
        value = json.loads(path.read_text())
        value["entries"][0]["items"] = value["entries"][0]["items"][1:]
        path.write_text(json.dumps(value))
    else:
        path.write_bytes(path.read_bytes()[:-20])
    engine = MemoryV4(config=fx.config(settings.store_dir))
    try:
        drill = s4.restore_drill(settings, settings.backup_dir / done["backup"]["archive"], apply=True, reconcile=True)
        assert not drill["ok"] and "purge_registry_" in drill["error"]
        target = tmp_path / "restored"
        manifest = s4.verify_archive(settings.backup_dir / done["backup"]["archive"], load_key(settings.backup_key), target)
        with pytest.raises(BackupError, match="purge_registry_missing"):
            recovery.prepare_recovery(target / s4.DB, settings.store_dir / s4.DB, manifest)
    finally:
        engine.close()
    refused = fx.preview(settings, project=OTHER)
    assert not refused["ok"] and refused["code"] in {"purge_registry_missing", "purge_registry_altered"}


# ------------------------------------------------------------------------------------------------- --item
def test_item_follows_provenance_and_the_marker_disappears(store):
    settings, ids = store
    database = settings.store_dir / s4.DB
    fact = ids[TARGET]["save"]["facts"]["added"][0]
    before = fx.project_rows(database, OTHER)
    seen = fx.preview(settings, item=fact)
    roles = {row["role"]: row["id"] for row in seen["closure"]}
    assert set(roles) == {"target", "source", "summary"} and roles["target"] == fact and seen["complete_closure"]
    assert roles["summary"] == ids[TARGET]["save"]["summary_id"]
    fixed = ids[TARGET]["fix"]["added"][0]
    assert f"item:{fixed}" in seen["cited_by"]["identifiers"] and f"task:{ids[TARGET]['task']}" in seen["cited_by"]["identifiers"]
    assert fx.apply(settings, item=fact)["ok"]
    left = {row[0] for row in fx.query(database, "SELECT id FROM items")}
    assert not left & set(roles.values()) and fixed in left
    assert fx.project_rows(database, OTHER)["item_versions"] == before["item_versions"]
    # Texts only the purged items and their receipts held. ('fact ...' is also a JSON prefix of nothing else.)
    for text in (f"message {MARK}", f"summary {MARK}", f"fact {MARK}", f"entity {MARK}", f"facet {MARK}"):
        assert fx.holders(settings.store_dir, fx.forms(text)) == [], text
    events = [json.loads(r) for (r,) in fx.query(database, "SELECT record_json FROM change_events WHERE project=?",
                                                 ("project:" + TARGET,))]
    touched = [e for e in events if "purged" in e]
    assert touched and all(e["reason"] is None for e in touched)
    assert all(fact not in json.dumps(e) for e in events)


def test_item_cited_elsewhere_is_reported_and_kept_unless_included(store, monkeypatch):
    settings, _ = store
    engine = MemoryV4(config=fx.config(settings.store_dir))
    episode = engine.add_episode("shared source secret-ish", project=TARGET)
    one, two = (engine.add_facts([{"text": f"fact {n}"}], project=TARGET, parent_ids=[episode.id])["added"][0] for n in "ab")
    foreign = engine.add_facts([{"text": "foreign"}], project=OTHER, parent_ids=[one])["added"][0]
    engine.close()
    seen = fx.preview(settings, item=one)
    assert [r["id"] for r in seen["closure"]] == [one] and not seen["complete_closure"]
    assert [(r["id"], r["cited_by"]) for r in seen["held"]] == [(episode.id, [two])]
    assert seen["cited_by"]["identifiers"] == [f"item:{foreign}"]
    wide = fx.preview(settings, item=one, include=[two])
    assert {r["id"]: r["role"] for r in wide["closure"]} == {one: "target", two: "included", episode.id: "source"}
    kept = fx.preview(settings, item=one, include=[two], keep=[episode.id])
    assert {r["id"] for r in kept["closure"]} == {one, two} and kept["held"][0]["kept_on_request"]
    assert fx.apply(settings, item=one)["ok"]
    left = {r[0] for r in fx.query(settings.store_dir / s4.DB, "SELECT id FROM items")}
    assert one not in left and {two, episode.id, foreign} <= left
    assert fx.preview(settings, item=two, include=[foreign])["code"] == "other_project"


def test_the_same_text_elsewhere_is_reported(store):
    settings, _ = store
    engine = MemoryV4(config=fx.config(settings.store_dir))
    item = engine.add_episode("a phrase repeated", project=TARGET)
    copy = engine.add_episode("before, a phrase repeated, after", project=OTHER)
    engine.close()
    assert fx.preview(settings, item=item.id)["same_text_elsewhere"] == {"total": 1, "identifiers": [f"item:{copy.id}"]}


def test_a_project_is_purged_with_its_aliases(store, tmp_path, monkeypatch):
    settings, _ = store
    document = tmp_path / "registry.json"
    document.write_text(json.dumps({"schema_version": 1, "projects": [{"id": "prj_x", "aliases": [TARGET, "old-name"]}]}))
    document.chmod(0o600)
    with MemoryV4(config=fx.config(settings.store_dir)) as engine:
        engine.add_episode("under the former name", project="old-name", item_id="former")
    monkeypatch.setenv("MEMORY_V4_PROJECT_REGISTRY", str(document))
    seen = fx.preview(settings, project="old-name")
    assert seen["project_labels"] == sorted(["prj_x", TARGET, "old-name"]) and "former" in seen["identifiers"]["items"]
    assert fx.preview(settings, project=OTHER)["project_labels"] == [OTHER]      # a label the registry does not know
    assert fx.apply(settings, project="prj_x")["ok"]
    assert {r[0] for r in fx.query(settings.store_dir / s4.DB, "SELECT DISTINCT project FROM items")} == {OTHER}


# ------------------------------------------------------------------------------------------------- refusals
def refused(settings, code, **selection):
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in settings.store_dir.iterdir() if p.is_file()}
    result = purge_mod.purge(settings, **selection)
    assert (result["ok"], result["code"], result["store_modified"]) == (False, code, False), result
    assert before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in settings.store_dir.iterdir() if p.is_file()}
    assert not list(settings.store_dir.glob(purge_mod.STAGE + "*"))
    return result


def test_refusals_change_nothing(store, monkeypatch):
    settings, _ = store
    refused(settings, "project_required", project="*")
    refused(settings, "project_required", project=" ")
    refused(settings, "project_not_found", project="unknown")
    refused(settings, "item_not_found", item="unknown")
    refused(settings, "confirmation_required", project=TARGET, apply=True)
    refused(settings, "invalid_options", project=TARGET, item="x")
    refused(settings, "invalid_options", project=TARGET, keep=["x"])
    refused(settings, "preview_stale", project=TARGET, apply=True, confirm="0" * 64)
    other = fx.preview(settings, project=OTHER)["confirm"]
    refused(settings, "preview_stale", project=TARGET, apply=True, confirm=other)
    confirm = fx.preview(settings, project=TARGET)["confirm"]
    with monkeypatch.context() as context:
        context.setenv("MEMORY_V4_WRITE_MODE", "read_only")
        refused(settings, "maintenance_window", project=TARGET, apply=True, confirm=confirm)
    settings.backup_key.unlink()
    failed = refused(settings, "backup_required", project=TARGET, apply=True, confirm=confirm)
    assert "key" in failed["backup_error"].lower() and not (settings.ops_dir / "purge-registry").exists()


def test_a_live_server_or_a_changed_store_is_refused(store):
    settings, _ = store
    seen = fx.preview(settings, project=TARGET)
    lock = WriterLock(settings.store_dir)
    try:
        refused(settings, "store_in_use", project=TARGET)
        refused(settings, "store_in_use", project=TARGET, apply=True, confirm=seen["confirm"])
    finally:
        lock.close()
    with MemoryV4(config=fx.config(settings.store_dir)) as engine:
        engine.add_episode("written after the preview", project=OTHER)
    stale = refused(settings, "preview_stale", project=TARGET, apply=True, confirm=seen["confirm"])
    assert "confirm" not in stale                # a new digest only ever comes with a preview


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_a_read_only_store_is_refused(store):
    settings, _ = store
    confirm = fx.preview(settings, project=TARGET)["confirm"]
    os.chmod(settings.store_dir, 0o500)
    try:
        refused(settings, "store_read_only", project=TARGET, apply=True, confirm=confirm)
    finally:
        os.chmod(settings.store_dir, 0o700)


def test_a_jsonl_store_and_a_missing_store_are_refused_clearly(tmp_path):
    settings = fx.ops_settings(tmp_path)
    settings.store_dir.mkdir()
    assert purge_mod.purge(settings, project="p")["code"] == "store_missing"
    (settings.store_dir / "items.jsonl").write_text("")
    result = purge_mod.purge(settings, project="p")
    assert result["code"] == "backend_unsupported" and "JSONL" in result["error"]
    assert [p.name for p in settings.store_dir.iterdir()] == ["items.jsonl"]


# ------------------------------------------------------------------------------------------------- cuts
def boundaries(settings, root):
    points = []
    trial = clone(settings, root / "trace")
    assert fx.apply(trial, project=TARGET, fault=points.append)["ok"]
    return points


def clone(settings, root):
    root.mkdir()
    shutil.copytree(settings.store_dir, root / "store")
    return fx.ops_settings(root)


@pytest.fixture
def small(tmp_path, monkeypatch):
    """A small store without the migrated archive: the matrix runs one purge per boundary."""
    fx.no_machine_guard(monkeypatch)
    monkeypatch.delenv("MEMORY_V4_OPS_DIR", raising=False)
    settings = fx.ops_settings(tmp_path)
    with MemoryV4(config=fx.config(settings.store_dir)) as engine:
        engine.execute_request("memory_add_facts", json.dumps(["project", TARGET]), {"x": MARK}, "r",
                               lambda: engine.add_facts([{"text": MARK}], project=TARGET), raw_args_sha256="a" * 64)
        engine.blocks.set("b", MARK, project=TARGET)
        engine.add_episode("kept", project=OTHER, item_id="kept")
    return settings


def test_every_cut_leaves_the_store_before_or_after_and_the_rerun_completes(small, tmp_path):
    points = boundaries(small, tmp_path)
    assert {"after_plan", "after_backup", "after_stage_copy", "before_commit", "after_commit", "before_vacuum", "after_vacuum",
            "during_stage_copy", "after_stage_verify", "before_registry_replace", "after_registry", "after_swap",
            "before_log"} <= set(points)
    swap = points.index("after_swap")
    original = fx.inventory(small)
    needles = fx.forms(MARK)
    for ordinal, label in enumerate(points):
        case = clone(small, tmp_path / f"cut-{ordinal}")
        confirm = fx.preview(case, project=TARGET)["confirm"]
        count = -1

        def fault(point):
            nonlocal count
            count += 1
            if count == ordinal:
                raise OSError(errno.ENOSPC, "injected full disk at " + point)
        result = purge_mod.purge(case, project=TARGET, apply=True, confirm=confirm, fault=fault)
        assert not list(case.store_dir.glob(purge_mod.STAGE + "*")) or ordinal >= swap
        if ordinal < swap:
            assert not result["ok"] and not result["store_modified"], (label, result)
            assert fx.inventory(case) == original, label
            assert not list((case.ops_dir / "purge-registry").glob("*.json")), label      # a failure withdraws its entry
            assert not list(case.backup_dir.glob("sqlite-s4-*")), label              # and leaves no clear copy
            again = fx.apply(case, project=TARGET)          # a fresh preview, then the purge completes
            assert again["ok"], (label, again)
        else:
            assert result["ok"] and result["warnings"], (label, result)
            again = purge_mod.purge(case, project=TARGET, apply=True, confirm=confirm)
            assert again["ok"] and again["already_purged"] and not again["store_modified"]
        assert fx.holders(case.store_dir, needles) == [], label
        assert len(registry_mod.load(registry_file(case)).entries) == 1
        assert [r[0] for r in fx.query(case.store_dir / s4.DB, "SELECT id FROM items")] == ["kept"]
        shutil.rmtree(tmp_path / f"cut-{ordinal}")


class Cut(BaseException):
    """As a killed process: nothing is tidied, nothing is withdrawn."""


def cut_at(label, settings, monkeypatch, **selection):
    def fault(point):
        if point == label:
            raise Cut()
    with monkeypatch.context() as context:
        context.setattr(purge_mod, "_remove", lambda *a: False)
        with pytest.raises(Cut):
            fx.apply(settings, fault=fault, **selection)


def test_a_purge_cut_after_its_registry_is_finished_by_resume_or_by_the_same_command(small, tmp_path, monkeypatch):
    twin = clone(small, tmp_path / "twin")
    confirm = fx.preview(twin, project=TARGET)["confirm"]
    for settings in (small, twin):
        cut_at("after_registry", settings, monkeypatch, project=TARGET)
    assert len(list(small.store_dir.glob(purge_mod.STAGE + "*"))) == 1
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(small.ops_dir))
    with pytest.raises(registry_mod.PurgeRegistryError, match="purge_registry_not_applied"):     # decided: not served
        MemoryV4(config=fx.config(small.store_dir))
    seen = fx.preview(small, resume=True)
    assert seen["purge_registry"]["entries_to_apply"] == 1 and seen["purges"][0]["counts"]["items"] == 1 and seen["backup_before"]["needed"] is False
    assert any(purge_mod.STAGE in path for path in seen["clear_copies_left"])
    assert fx.preview(small, project=TARGET)["code"] == "purge_registry_not_applied"
    done = purge_mod.purge(small, resume=True, apply=True, confirm=seen["confirm"])
    assert done["ok"] and "backup" not in done and done["backup_not_needed"]["archive"]
    assert done["interrupted_copies_removed"] == 1 and "clear_copies_left" not in done
    assert fx.preview(small, resume=True)["code"] == "nothing_to_resume"
    same = purge_mod.purge(twin, project=TARGET, apply=True, confirm=confirm)
    assert same["ok"] and same["store_modified"] and "backup" not in same
    for settings in (small, twin):
        assert fx.holders(settings.store_dir, fx.forms(MARK)) == []
        assert len(registry_mod.load(registry_file(settings)).entries) == 1


def test_an_old_copy_put_back_is_not_served_until_the_registry_is_applied(small, tmp_path, monkeypatch):
    old = tmp_path / "old"
    shutil.copytree(small.store_dir, old)
    assert fx.apply(small, project=TARGET)["ok"]
    shutil.rmtree(small.store_dir)
    shutil.copytree(old, small.store_dir)
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(small.ops_dir))
    with pytest.raises(registry_mod.PurgeRegistryError, match="purge --resume"):
        MemoryV4(config=fx.config(small.store_dir))
    assert fx.preview(small, project=OTHER)["code"] == "purge_registry_not_applied"
    assert fx.apply(small, resume=True)["ok"]
    assert fx.holders(small.store_dir, fx.forms(MARK)) == []
    with MemoryV4(config=fx.config(small.store_dir)) as engine:
        assert engine.store.get("kept") and len(engine.store.items) == 1
    path = registry_file(small)
    path.write_bytes(path.read_bytes()[:-5])
    with pytest.raises(registry_mod.PurgeRegistryError, match="damaged"):
        MemoryV4(config=fx.config(small.store_dir))


def test_a_refused_store_is_not_opened_again_by_the_next_calls(small, tmp_path, monkeypatch):
    """Codex 4.5.0 Lot 5 r1: without --warm, every call (and every probe of a relay) opened the refused store again,
    taking the writer lease that the operator's purge needs. Refused once, it stays refused until the process restarts."""
    old = tmp_path / "old"
    shutil.copytree(small.store_dir, old)
    assert fx.apply(small, project=TARGET)["ok"]
    shutil.rmtree(small.store_dir)
    shutil.copytree(old, small.store_dir)
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(small.ops_dir))
    monkeypatch.setattr(server.Config, "from_env", staticmethod(lambda: fx.config(small.store_dir)))
    gate, opened = registry_mod.gate, []
    monkeypatch.setattr(registry_mod, "gate", lambda store: (opened.append(1), gate(store))[1])
    server.set_engine(None)
    try:
        answers = [server.local_call("memory_status", {"project": "*"}) for _ in range(3)]
        assert [(a["code"], a["outcome"]) for a in answers] == [("purge_registry_not_applied", "not_started")] * 3
        assert len({a["error"] for a in answers}) == 1 and "ERASE" in answers[0]["error"] and len(opened) == 1
        assert fx.apply(small, resume=True)["ok"]               # the server holds nothing: the purge is finished
        assert server.local_call("memory_status", {"project": "*"})["code"] == "purge_registry_not_applied"
        assert len(opened) == 1
        server.set_engine(None)                                 # what a restart of the process gives
        assert server.local_call("memory_status", {"project": "*"})["total"] == 1 and len(opened) == 2
    finally:
        server.set_engine(None)


def test_resuming_several_purges_publishes_them_one_by_one(small, tmp_path, monkeypatch):
    with MemoryV4(config=fx.config(small.store_dir)) as engine:
        engine.add_episode("one more", project="third", item_id="third")
    old = tmp_path / "old"
    shutil.copytree(small.store_dir, old)
    assert fx.apply(small, project=TARGET)["ok"] and fx.apply(small, item="third")["ok"]
    shutil.rmtree(small.store_dir)
    shutil.copytree(old, small.store_dir)
    publish, calls = purge_mod._publish, []

    def cut(*args):
        calls.append(args)
        if len(calls) == 2:
            raise OSError(errno.ENOSPC, "injected")
        return publish(*args)
    monkeypatch.setattr(purge_mod, "_publish", cut)
    partial = fx.apply(small, resume=True)
    assert (partial["ok"], partial["code"], partial["store_modified"]) == (False, "resume_incomplete", True)
    assert len(partial["purge_ids"]) == len(partial["not_applied"]) == 1 and "partially purged" in partial["error"]
    monkeypatch.setattr(purge_mod, "_publish", publish)
    seen = fx.preview(small, resume=True)
    assert len(seen["purges"]) == 1
    assert fx.apply(small, resume=True)["ok"]
    assert [r[0] for r in fx.query(small.store_dir / s4.DB, "SELECT id FROM items")] == ["kept"]


@pytest.mark.parametrize("failure", [sqlite3.OperationalError("database is locked"),
                                     purge_mod.PurgeRefused("store_in_use", "the store cannot be opened in WAL mode")],
                         ids=["sqlite_error", "refused"])
def test_a_second_connection_that_cannot_be_opened_says_the_store_is_partially_purged(small, tmp_path, monkeypatch,
                                                                                      failure):
    """Codex 4.5.0 Lot 5 r1: the connection of the next purge was opened outside the handler; its failure said "nothing
    was changed" although the first purge was published."""
    with MemoryV4(config=fx.config(small.store_dir)) as engine:
        engine.add_episode("one more", project="third", item_id="third")
    old = tmp_path / "old"
    shutil.copytree(small.store_dir, old)
    assert fx.apply(small, project=TARGET)["ok"] and fx.apply(small, item="third")["ok"]
    shutil.rmtree(small.store_dir)
    shutil.copytree(old, small.store_dir)
    live, opened = purge_mod._live, []

    def second_fails(directory):
        opened.append(directory)
        if len(opened) == 2:                    # the first is the source of the backup and of the first publication
            raise failure
        return live(directory)
    monkeypatch.setattr(purge_mod, "_live", second_fails)
    seen = fx.preview(small, resume=True)
    first, second = (p["purge_id"] for p in seen["purges"])
    partial = purge_mod.purge(small, resume=True, apply=True, confirm=seen["confirm"])
    assert (partial["ok"], partial["code"], partial["store_modified"]) == (False, "resume_incomplete", True)
    assert (partial["purge_ids"], partial["not_applied"]) == ([first], [second]) and len(opened) == 2
    assert "partially purged" in partial["error"] and "nothing was changed" not in partial["error"]
    assert "--resume" in partial["next_step"] and ("backup" in partial) != ("backup_not_needed" in partial)
    logged = json.loads((small.ops_dir / "logs" / "purge.jsonl").read_text().splitlines()[-1])
    assert (logged["code"], logged["purge_ids"], logged["not_applied"]) == ("resume_incomplete", [first], [second])
    assert {r[0] for r in fx.query(small.store_dir / s4.DB, "SELECT id FROM items")} == {"kept", "third"}
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(small.ops_dir))
    with pytest.raises(registry_mod.PurgeRegistryError, match="purge_registry_not_applied"):
        MemoryV4(config=fx.config(small.store_dir))           # refused until the rest is applied
    monkeypatch.setattr(purge_mod, "_live", live)
    rest = fx.preview(small, resume=True)
    assert [p["purge_id"] for p in rest["purges"]] == [second]
    assert purge_mod.purge(small, resume=True, apply=True, confirm=rest["confirm"])["ok"]
    assert [r[0] for r in fx.query(small.store_dir / s4.DB, "SELECT id FROM items")] == ["kept"]


def test_verification_stops_a_purge_that_would_touch_something_else(small, monkeypatch):
    original = fx.inventory(small)
    real = purge_mod.rows.execute

    def greedy(store, selection, changes):
        real(store, selection, changes)
        con = store._connection
        sql = con.execute("SELECT sql FROM sqlite_master WHERE name='item_versions_no_delete'").fetchone()[0]
        con.execute("DROP TRIGGER item_versions_no_delete")
        con.execute("DELETE FROM items WHERE id='kept'")
        con.execute("DELETE FROM item_versions WHERE item_id='kept'")
        con.execute(sql)
    monkeypatch.setattr(purge_mod.rows, "execute", greedy)
    result = fx.apply(small, project=TARGET)
    assert not result["ok"] and result["code"] == "purge_failed" and fx.inventory(small) == original
    assert not (small.ops_dir / "purge-registry").exists()


def test_an_error_of_sqlite_is_said_with_its_exact_name_and_no_value(tmp_path):
    """The first trial on Windows met "disk I/O error" once: SQLite has some thirty of them, told apart by this name."""
    with pytest.raises(sqlite3.OperationalError) as met:
        sqlite3.connect(tmp_path).execute("SELECT 1 FROM items")                 # a folder: cannot be opened
    name = "SQLITE_CANTOPEN_ISDIR" if sys.platform == "win32" else "SQLITE_CANTOPEN"      # what SQLite says there (trial r2)
    assert purge_mod._refused({"ok": False}, met.value) == {"ok": False, "code": "purge_failed", "error":
        f"OperationalError: unable to open database file ({name}); nothing was changed in the store"}
    assert purge_mod._refused({}, sqlite3.OperationalError("disk I/O error"))["error"] == (     # raised by Python: no name
        "OperationalError: disk I/O error; nothing was changed in the store")


# ------------------------------------------------------------------------------------------------- the registry
def test_the_registry_and_the_logs_hold_no_content_and_no_unsalted_digest(store):
    settings, ids = store
    assert fx.apply(settings, project=TARGET)["ok"]
    place = registry_mod.location_of(settings.store_dir).encode()           # the place of the store is there, on purpose
    raw = b"".join(p.read_bytes() for p in settings.ops_dir.rglob("*") if p.is_file()).replace(place, b"")
    names = [MARK, f"fact {MARK}", TARGET, ids[TARGET]["task"], *ids[TARGET]["save"]["facts"]["added"]]
    for text in names:
        for form in fx.forms(text):
            assert form not in raw or (
                text == TARGET and form not in registry_file(settings).read_bytes().replace(place, b"")), text
        for algorithm in ("sha1", "sha256", "md5"):
            assert hashlib.new(algorithm, text.encode()).hexdigest().encode() not in raw
    if os.name != "nt":
        assert registry_file(settings).stat().st_mode & 0o777 == 0o600


def test_two_purges_chain_and_an_archive_between_them_is_handled(store, tmp_path):
    settings, ids = store
    first = fx.apply(settings, item=ids[TARGET]["save"]["facts"]["added"][0])
    shutil.copytree(settings.backup_dir, tmp_path / "kept")          # the rotation keeps one archive per day
    second = fx.apply(settings, project=TARGET)
    shutil.copytree(settings.backup_dir, tmp_path / "kept", dirs_exist_ok=True)
    registry = registry_mod.load(registry_file(settings))
    assert [e["purge_id"] for e in registry.entries] == [*first["purge_ids"], *second["purge_ids"]]
    engine = MemoryV4(config=fx.config(settings.store_dir))
    try:
        for report, expected in ((first, 2), (second, 1)):
            drill = s4.restore_drill(settings, tmp_path / "kept" / report["backup"]["archive"], apply=True, reconcile=True)
            assert drill["ok"], drill["error"]
            assert len(drill["purge"]["purge_ids"]) == expected
    finally:
        engine.close()


def test_jsonl_journal_refuses_a_purged_receipt_too(tmp_path):
    (tmp_path / "requests.jsonl").write_text(json.dumps({"scope": "p", "request_id": "r", "state": "complete",
                                                         "fingerprint": "", "purged": "0" * 32, "result": None}) + "\n")
    with pytest.raises(RequestPurgedError):
        RequestJournal(tmp_path).execute("p", "r", "op", {}, lambda: pytest.fail("must not run"), lambda: None)


def test_cli_previews_by_default_and_exits_2_on_refusal(small, monkeypatch, capsys):
    for name, value in (("MEMORY_V4_DIR", small.store_dir), ("MEMORY_V4_BACKUP_DIR", small.backup_dir),
                        ("MEMORY_V4_BACKUP_KEY", small.backup_key), ("MEMORY_V4_OPS_DIR", small.ops_dir),
                        ("MEMORY_V4_TOKEN_FILE", small.token_file)):
        monkeypatch.setenv(name, str(value))
    assert cli.main(["purge", "--project", TARGET]) == 0
    seen = json.loads(capsys.readouterr().out)
    assert seen["mode"] == "preview" and any("SSD" in line for line in seen["limits"])
    assert cli.main(["purge", "--project", "*"]) == 2
    assert json.loads(capsys.readouterr().out)["code"] == "project_required"
    assert cli.main(["purge", "--project", TARGET, "--apply", "--confirm", seen["confirm"]]) == 0
    assert json.loads(capsys.readouterr().out)["store_modified"] is True
    with pytest.raises(SystemExit):
        cli.main(["purge"])
