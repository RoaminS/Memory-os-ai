"""4.5.0, Lot 5: the findings of the second adversarial review: what ``--resume`` may erase, its backup, the purge of a
trial copy, the limits; and the truth of the report when each step fails at each rank of a resumed purge. Lexical profile, no ML package; the last two tests start servers on ephemeral loopback ports."""
import errno
import json
import os
import shutil
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import replace

import pytest

import purge_fixture_450 as fx
from memory_os_v4 import MemoryV4, server
from memory_os_v4 import purge_registry as registry_mod
from memory_os_v4 import purge_rows as rows
from memory_os_v4.ops import purge as purge_mod
from memory_os_v4.ops import sqlite_archive
from memory_os_v4.ops import sqlite_backup as s4
from memory_os_v4.ops.auth import write_secret_file
from memory_os_v4.purge_registry import PurgeRegistryError
from memory_os_v4.sqlite_store import MIN_SQLITE

pytestmark = pytest.mark.skipif(sqlite3.sqlite_version_info < MIN_SQLITE, reason="SQLite runtime too old")
TARGET, OTHER = fx.TARGET, fx.OTHER


@pytest.fixture
def settings(tmp_path, monkeypatch):
    fx.no_machine_guard(monkeypatch)
    for name in ("MEMORY_V4_OPS_DIR", "MEMORY_V4_WRITE_MODE", "MEMORY_V4_PROJECT_REGISTRY"):
        monkeypatch.delenv(name, raising=False)
    return fx.ops_settings(tmp_path)


def engine_at(settings):
    return MemoryV4(config=fx.config(settings.store_dir))


def tool(monkeypatch, engine, name, arguments):
    with monkeypatch.context() as context:
        context.setattr(server, "_engine", engine)
        result = server.local_call(name, arguments)
    assert "error" not in result and result.get("ok") is not False, (name, result)
    return result


def items(settings):
    return {r[0] for r in fx.query(settings.store_dir / s4.DB, "SELECT id FROM items")}


def archives(settings):
    return {p.name for p in settings.backup_dir.glob("*.mosb")} if settings.backup_dir.is_dir() else set()


def put_back(settings, old):
    shutil.rmtree(settings.store_dir)
    shutil.copytree(old, settings.store_dir)


def registries(settings):
    return [registry_mod.load(p) for p in sorted((settings.ops_dir / "purge-registry").glob("*.json"))]


# ------------------------------------------------------------------------------------- only named versions go
def test_a_task_updated_since_is_kept_whole_listed_and_backed_up(settings, tmp_path, monkeypatch):
    engine = engine_at(settings)
    engine.add_episode("kept", project=OTHER, item_id="k")
    task = tool(monkeypatch, engine, "memory_task_create", {"project": TARGET, "title": "task", "request_id": "t", "next_action": "x"})
    engine.close()
    shutil.copytree(settings.store_dir, tmp_path / "old")
    assert fx.apply(settings, project=TARGET)["ok"]
    put_back(settings, tmp_path / "old")
    engine, tag = engine_at(settings), task["etag"]
    for number in range(3):
        tag = tool(monkeypatch, engine, "memory_task_update", {
            "project": TARGET, "task_id": task["task_id"], "expected_etag": tag, "request_id": f"u{number}", "reason": "r",
            "patch": {"next_action": f"NEW WORK {number}"}})["etag"]
    engine.close()
    database = settings.store_dir / s4.DB
    before = fx.query(database, "SELECT * FROM task_versions ORDER BY revision")
    seen = fx.preview(settings, resume=True)
    done = purge_mod.purge(settings, resume=True, apply=True, confirm=seen["confirm"])
    assert done["ok"] and len(before) == 4
    assert fx.query(database, "SELECT * FROM task_versions ORDER BY revision") == before
    assert seen["kept_because_changed"]["tasks"] == seen["kept_not_in_registry"]["tasks"] == [task["task_id"]]
    assert seen["purges"][0]["will_erase"]["tasks"] == [] and any("KEPT whole" in n for n in seen["notices"])
    receipts = {json.loads(r)["request_id"]: json.loads(r) for (r,) in fx.query(
        database, "SELECT record_json FROM request_receipts") if json.loads(r)["explicit"]}
    assert all(receipts[name]["result"]["title"] == "task" for name in ("t", "u0", "u1", "u2"))     # nothing half erased
    assert done["backup"]["verified"] and done["backup"]["archive"] in archives(settings)
    assert fx.apply(settings, project=TARGET)["ok"]          # a normal purge, with its backup, erases it
    assert fx.query(database, "SELECT count(*) FROM task_versions") == [(0,)] and fx.holders(settings.store_dir, [b"NEW WORK"]) == []


def _changed_item(engine, monkeypatch, ids):
    engine.forget(ids["item"], project=TARGET)


def _changed_block(engine, monkeypatch, ids):
    engine.blocks.cas_enabled = False
    engine.blocks.set("b", "block changed since", project=TARGET)


def _changed_task(engine, monkeypatch, ids):
    tool(monkeypatch, engine, "memory_task_update", {"project": TARGET, "task_id": ids["task"], "expected_etag": ids["etag"],
                                                     "patch": {"title": "changed since"}, "request_id": "u", "reason": "r"})


def _changed_document(engine, monkeypatch, ids):
    engine.add_document("doc.md", "a newer text of the same document", project=TARGET)


FAMILIES = {"items": _changed_item, "blocks": _changed_block, "tasks": _changed_task, "documents": _changed_document}


@pytest.mark.parametrize("family", [*FAMILIES, "nothing"])
def test_for_every_family_one_newer_version_keeps_the_whole_thing(settings, tmp_path, monkeypatch, family):
    engine = engine_at(settings)
    engine.add_episode("kept", project=OTHER, item_id="k")
    ids = {"item": engine.add_facts([{"text": "the fact"}], project=TARGET, parent_ids=[])["added"][0],
           "alone": engine.add_episode("untouched", project=TARGET).id}
    engine.blocks.cas_enabled = False
    engine.blocks.set("b", "first block", project=TARGET)
    ids["doc"] = engine.add_document("doc.md", " ".join(f"word{n}" for n in range(400)), project=TARGET)["chunk_ids"]
    made = tool(monkeypatch, engine, "memory_task_create", {"project": TARGET, "title": "t", "request_id": "t"})
    ids.update(task=made["task_id"], etag=made["etag"])
    engine.close()
    shutil.copytree(settings.store_dir, tmp_path / "old")
    assert fx.apply(settings, project=TARGET)["ok"]
    put_back(settings, tmp_path / "old")
    database = settings.store_dir / s4.DB
    if family != "nothing":
        with engine_at(settings) as engine:
            FAMILIES[family](engine, monkeypatch, ids)

    def state():
        con = sqlite3.connect(f"file:{database}?mode=ro&immutable=1", uri=True)
        try:
            documents = [r[0] for r in con.execute("SELECT id FROM items WHERE kind='doc'")]
            return {"items": con.execute("SELECT * FROM item_versions WHERE item_id=? ORDER BY 2", (ids["item"],)).fetchall(),
                    "blocks": con.execute("SELECT * FROM block_versions ORDER BY 1").fetchall(),
                    "tasks": con.execute("SELECT * FROM task_versions ORDER BY 2").fetchall(),
                    "documents": sorted(documents)}
        finally:
            con.close()
    before = state()
    seen = fx.preview(settings, resume=True)
    assert fx.apply(settings, resume=True)["ok"]
    after = state()
    for name in FAMILIES:
        assert after[name] == (before[name] if name == family else []), name
    assert ids["alone"] not in items(settings) and "k" in items(settings)
    changed = seen["kept_because_changed"]
    listed = {"items": changed["items"], "blocks": changed["blocks"], "tasks": changed["tasks"], "documents": changed["items"]}
    if family == "nothing":
        assert not any(changed.values())
    else:
        assert len(listed[family]) == (len(ids["doc"]) if family == "documents" else 1)
        # The events that name it stay with it, and are listed too.
        assert changed["events"] and set(changed["events"]) <= {
            r[0] for r in fx.query(database, "SELECT sequence FROM change_events")}


def test_a_resume_says_what_will_point_to_nothing(settings, tmp_path):
    with engine_at(settings) as engine:
        engine.add_episode("gone", project=TARGET, item_id="a")
        engine.add_episode("kept", project=OTHER, item_id="k")
    shutil.copytree(settings.store_dir, tmp_path / "old")
    assert fx.apply(settings, item="a")["ok"]
    put_back(settings, tmp_path / "old")
    with engine_at(settings) as engine:
        fact = engine.add_facts([{"text": "a new fact"}], project=TARGET, parent_ids=["a"])["added"][0]
    seen = fx.preview(settings, resume=True)
    assert seen["cited_by"]["identifiers"] == [f"item:{fact}"] and any("cited_by" in n for n in seen["notices"])
    assert fx.apply(settings, resume=True)["ok"] and items(settings) == {"k", fact}


def test_a_recovery_keeps_what_the_authority_kept(settings, tmp_path, monkeypatch):
    """An older archive, after a resume that kept a changed task, block, fact and document: the authority still has them, so
    has the restored copy; once purged there for good, the same archive gives nothing back."""
    from memory_os_v4.ops import sqlite_recovery as recovery
    from memory_os_v4.ops.backup import load_key

    engine = engine_at(settings)
    engine.add_episode("GONE", project=TARGET, item_id="gone")
    engine.add_episode("kept", project=OTHER, item_id="k")
    fact = engine.add_facts([{"text": "the fact"}], project=TARGET)["added"][0]
    chunks = engine.add_document("doc.md", " ".join(f"word{n}" for n in range(400)), project=TARGET)["chunk_ids"]
    engine.blocks.cas_enabled = False
    engine.blocks.set("changed", "first block", project=TARGET)
    engine.blocks.set("gone", "GONE block", project=TARGET)
    task = tool(monkeypatch, engine, "memory_task_create", {"project": TARGET, "title": "kept task", "request_id": "t"})
    engine.close()
    shutil.copytree(settings.store_dir, tmp_path / "old")
    first = fx.apply(settings, project=TARGET)
    archive = tmp_path / first["backup"]["archive"]
    shutil.copy(settings.backup_dir / archive.name, archive)
    put_back(settings, tmp_path / "old")
    engine = engine_at(settings)
    tool(monkeypatch, engine, "memory_task_update", {"project": TARGET, "task_id": task["task_id"], "expected_etag": task["etag"],
                                                     "patch": {"next_action": "since"}, "request_id": "u", "reason": "r"})
    engine.forget(fact, project=TARGET)
    engine.add_document("doc.md", "a newer text", project=TARGET)
    engine.blocks.cas_enabled = False
    engine.blocks.set("changed", "second block", project=TARGET)
    engine.close()
    assert fx.apply(settings, resume=True)["ok"]

    def restored(name):
        target = tmp_path / name
        manifest = s4.verify_archive(archive, load_key(settings.backup_key), target)
        with engine_at(settings):
            recovery.prepare_recovery(target / s4.DB, settings.store_dir / s4.DB, manifest,
                                      registry_dir=settings.ops_dir / "purge-registry")
        (target / "MANIFEST.json").unlink()
        assert fx.holders(target, [b"GONE"]) == []
        return [{r[0] for r in fx.query(target / s4.DB, sql)} for sql in (
            "SELECT id FROM items", "SELECT json_extract(record_json,'$.text') FROM block_versions", "SELECT task_id FROM task_versions")]
    assert restored("first") == [{"k", fact, *chunks}, {"first block"}, {task["task_id"]}]
    assert fx.apply(settings, project=TARGET)["ok"]
    assert restored("second") == [{"k"}, set(), set()]


# ------------------------------------------------------------------------------------- the backup of a resume
class Cut(BaseException):
    pass


def cut(settings, label="after_registry", **selection):
    def fault(point):
        if point == label:
            raise Cut()
    with pytest.raises(Cut):
        fx.apply(settings, fault=fault, **selection)


def seed(settings):
    with engine_at(settings) as engine:
        engine.add_episode("SECRETAAA", project=TARGET, item_id="a")
        engine.add_episode("kept", project=OTHER, item_id="k")


@pytest.mark.parametrize("change", ["nothing", "another_project", "archive_gone", "archive_damaged"])
def test_a_resume_makes_a_backup_unless_the_store_is_the_one_already_backed_up(settings, change):
    seed(settings)
    cut(settings, project=TARGET)
    (first,) = archives(settings)
    if change == "another_project":
        with engine_at(settings) as engine:
            engine.add_episode("written since", project=OTHER, item_id="n")
    elif change == "archive_gone":
        (settings.backup_dir / first).unlink()
    elif change == "archive_damaged":
        path = settings.backup_dir / first
        raw = path.read_bytes()
        path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))       # another byte, always: that of the seal is random
    seen = fx.preview(settings, resume=True)
    assert seen["backup_before"]["needed"] is (change != "nothing") and seen["backup_before"]["reason"]
    done = purge_mod.purge(settings, resume=True, apply=True, confirm=seen["confirm"])
    assert done["ok"], done
    if change == "nothing":
        assert "backup" not in done and done["backup_not_needed"]["archive"] == first and done["backup_not_needed"]["reason"]
    else:
        assert done["backup"]["verified"] and done["backup"]["archive"] in archives(settings) - {first}
    assert fx.holders(settings.store_dir, [b"SECRETAAA"]) == []


def test_a_resume_whose_backup_fails_changes_nothing(settings, monkeypatch):
    seed(settings)
    cut(settings, project=TARGET)
    with engine_at(settings) as engine:
        engine.add_episode("written since", project=OTHER, item_id="n")
    before = fx.inventory(settings)
    monkeypatch.setattr(sqlite_archive, "build", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "full")))
    result = fx.apply(settings, resume=True)
    assert (result["code"], result["store_modified"]) == ("backup_required", False) and fx.inventory(settings) == before
    assert len(registries(settings)[0].entries) == 1        # still decided


# ------------------------------------------------------------------------------------- copies and places
def trial_of(settings, tmp_path, name="trial"):
    trial = replace(settings, store_dir=tmp_path / name)
    shutil.copytree(settings.store_dir, trial.store_dir)
    return trial


def notice_of(settings):
    with engine_at(settings) as engine:
        return engine.store.purge_notice


def test_the_purge_of_a_trial_copy_never_stops_the_original(settings, tmp_path, monkeypatch):
    """The scenario of the review: everything configured as documented, the server runs during the rehearsal."""
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    engine = engine_at(settings)
    engine.add_episode("kept", project=OTHER, item_id="k")
    task = tool(monkeypatch, engine, "memory_task_create", {"project": TARGET, "title": "t", "request_id": "t"})
    engine.close()
    trial = trial_of(settings, tmp_path)
    original = engine_at(settings)
    assert fx.apply(trial, project=TARGET)["ok"]
    tool(monkeypatch, original, "memory_task_update", {"project": TARGET, "task_id": task["task_id"], "expected_etag": task["etag"],
                                                       "patch": {"next_action": "NEW WORK"}, "request_id": "u", "reason": "r"})
    original.close()
    with engine_at(settings) as engine:                      # it starts again, with its work
        assert tool(monkeypatch, engine, "memory_task_get", {"project": TARGET, "task_id": task["task_id"]})["next_action"] == "NEW WORK"
    assert notice_of(settings) == registry_mod.ELSEWHERE     # it still holds what the trial was purged of: said, no more
    seen = fx.preview(settings, project=TARGET)              # and its own purge is an ordinary one, with its backup
    assert seen["ok"] and seen["purges_of_other_copies"] == [registry_mod.location_of(trial.store_dir)]
    assert any("does not concern this store" in n for n in seen["notices"])
    done = fx.apply(settings, project=TARGET)
    assert done["ok"] and done["backup"]["verified"] and len(registries(settings)) == 2
    for place in (settings, trial):                          # nothing of the other purge is left here: nothing to say
        assert notice_of(place) is None


def test_a_copy_first_opened_after_the_original_was_purged_again_opens_every_time(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    seed(settings)
    with engine_at(settings) as engine:
        engine.add_episode("third", project="third", item_id="t")
    shutil.copytree(settings.store_dir, tmp_path / "old")
    assert fx.apply(settings, project=TARGET)["ok"]
    copy = trial_of(settings, tmp_path, "copy")
    assert fx.apply(settings, project="third")["ok"]
    for _ in range(3):
        with engine_at(copy) as engine:
            assert set(engine.store.items) == {"k", "t"} and engine.store.purge_notice == registry_mod.ELSEWHERE
    assert len(registries(settings)) == 2                    # its place is recorded once, with what it contains
    put_back(copy, tmp_path / "old")
    with pytest.raises(PurgeRegistryError, match="purge_registry_not_applied"):
        engine_at(copy)


@pytest.mark.parametrize("opened", [False, True], ids=["trial_not_opened", "trial_opened"])
def test_neither_is_the_original_of_a_store_already_purged(settings, tmp_path, monkeypatch, opened):
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    seed(settings)
    with engine_at(settings) as engine:
        engine.add_episode("third", project="third", item_id="t")
    assert fx.apply(settings, project=TARGET)["ok"]
    trial = trial_of(settings, tmp_path)
    if opened:
        engine_at(trial).close()                             # its place is now known to the same registry
    assert fx.apply(trial, project="third")["ok"]
    with engine_at(settings) as engine:
        assert set(engine.store.items) == {"k", "t"}
    assert fx.apply(settings, item="k")["ok"]                # and the other way round
    with engine_at(trial) as engine:
        assert set(engine.store.items) == {"k"}


def test_an_older_copy_at_the_same_place_is_refused_however_the_place_is_spelled(settings, tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    seed(settings)
    shutil.copytree(settings.store_dir, tmp_path / "old")
    assert fx.apply(settings, project=TARGET)["ok"]
    put_back(settings, tmp_path / "old")
    spellings = [settings.store_dir, settings.store_dir / ".." / "store"]
    if os.name != "nt":
        (tmp_path / "link").symlink_to(settings.store_dir)
        spellings.append(tmp_path / "link")
    if (tmp_path / "STORE").exists():                        # a volume that ignores case
        spellings.append(tmp_path / "STORE")
    for path in spellings:
        with pytest.raises(PurgeRegistryError, match="purge_registry_not_applied"):
            engine_at(replace(settings, store_dir=path))
    caplog.clear()
    registry_mod._noticed.clear()
    with engine_at(replace(settings, store_dir=tmp_path / "old")) as engine:     # another place: another copy, said so
        assert set(engine.store.items) == {"a", "k"} and engine.store.purge_notice == registry_mod.ELSEWHERE
    (said,) = [r.getMessage() for r in caplog.records if registry_mod.ELSEWHERE in r.getMessage()]
    assert "OLDER copy" in said and "ORIGINAL of a trial copy: nothing to do" in said and "only with --apply --confirm" in said and str(tmp_path) not in said


@pytest.mark.parametrize("sides", [True, False], ids=["with_wal_and_shm", "without"])
def test_an_older_copy_put_back_is_not_backed_up(settings, tmp_path, sides):
    """With its side files, the server stopped, v5 made a fresh archive of the purged content."""
    seed(settings)
    shutil.copytree(settings.store_dir, tmp_path / "old")
    assert fx.apply(settings, project=TARGET)["ok"]
    put_back(settings, tmp_path / "old")
    before = archives(settings)
    holder = sqlite3.connect(settings.store_dir / s4.DB) if sides else None      # keeps the pair of a server that was cut
    try:
        if sides:
            holder.execute("SELECT count(*) FROM items").fetchone()
        for apply in (False, True):
            result = s4.backup(settings, apply=apply)
            assert (result["ok"], result["code"]) == (False, "purge_registry_not_applied"), result
    finally:
        if sides:
            holder.close()
    assert archives(settings) == before and fx.holders(settings.backup_dir, [b"SECRETAAA"]) == []
    assert not list(settings.backup_dir.glob("sqlite-s4-*"))
    assert fx.apply(settings, resume=True)["ok"]             # the purge still backs up the store it is about to purge
    with engine_at(settings):
        assert s4.backup(settings, apply=True)["ok"]


def test_on_windows_the_place_is_the_final_path_of_the_directory(settings, monkeypatch):
    """The branch of another system, without its kernel: ``_winfs`` reads the final path by handle (junctions, case)."""
    settings.store_dir.mkdir()
    asked = []
    monkeypatch.setattr(registry_mod._winfs, "WINDOWS", True)
    monkeypatch.setattr(registry_mod._winfs, "directory_final_path", lambda path: asked.append(path) or r"C:\Data\Store")
    assert registry_mod.location_of(settings.store_dir) == r"C:\Data\Store" and asked == [os.path.realpath(settings.store_dir)]


def test_a_trial_copy_promoted_to_the_original_place_protects_that_place(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    seed(settings)
    trial = trial_of(settings, tmp_path)
    assert fx.apply(trial, project=TARGET)["ok"]
    shutil.move(settings.store_dir, tmp_path / "former")
    shutil.move(trial.store_dir, settings.store_dir)
    with engine_at(settings) as engine:
        assert set(engine.store.items) == {"k"}
    put_back(settings, tmp_path / "former")                  # the former original comes back
    with pytest.raises(PurgeRegistryError, match="purge_registry_not_applied"):
        engine_at(settings)
    assert fx.apply(settings, resume=True)["ok"]
    with engine_at(settings) as engine:
        assert set(engine.store.items) == {"k"}


def test_two_pasts_meet_at_one_place(settings, tmp_path, monkeypatch):
    """The original was purged of one thing, its trial copy of another; the trial then takes the place of the original."""
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    seed(settings)
    with engine_at(settings) as engine:
        engine.add_episode("third", project="third", item_id="t")
    trial = trial_of(settings, tmp_path)
    assert fx.apply(trial, project="third")["ok"] and fx.apply(settings, project=TARGET)["ok"]
    put_back(settings, trial.store_dir)
    with pytest.raises(PurgeRegistryError, match="purge_registry_not_applied"):
        engine_at(settings)                                  # it still holds what was purged here
    done = fx.apply(settings, resume=True)
    assert done["ok"] and done["purge_registry"]["entries_in_store"] == 2
    with engine_at(settings) as engine:
        assert set(engine.store.items) == {"k"}
        saved = s4.backup(settings, apply=True)
        drill = s4.restore_drill(settings, settings.backup_dir / saved["archive"], apply=True, reconcile=True)
        assert drill["ok"], drill["error"]
    assert fx.preview(settings, resume=True)["code"] == "nothing_to_resume"


def test_a_purge_of_another_copy_is_applied_here_only_on_request(settings, tmp_path):
    seed(settings)
    trial = trial_of(settings, tmp_path)
    assert fx.apply(trial, project=TARGET)["ok"]
    seen = fx.preview(settings, resume=True)
    assert "ANOTHER copy" in seen["notices"][0] and seen["purge_registry"]["entries_to_apply"] == 0
    assert seen["purges"][0]["will_erase"]["items"] == ["a"]
    done = purge_mod.purge(settings, resume=True, apply=True, confirm=seen["confirm"])
    assert done["ok"] and items(settings) == {"k"} and items(trial) == {"k"}


# ------------------------------------------------------------------------------------- limits, messages
def test_a_registry_that_would_be_too_large_is_refused_before_anything(settings, monkeypatch):
    seed(settings)
    before = fx.inventory(settings)
    confirm = fx.preview(settings, project=TARGET)["confirm"]
    monkeypatch.setattr(registry_mod, "MAX_BYTES", 500)
    for result in (fx.preview(settings, project=TARGET),
                   purge_mod.purge(settings, project=TARGET, apply=True, confirm=confirm)):
        assert (result["code"], result["store_modified"]) == ("purge_registry_full", False)
    monkeypatch.setattr(registry_mod, "check_room", lambda *a: None)          # the exact check, if the estimate let it pass
    result = purge_mod.purge(settings, project=TARGET, apply=True, confirm=confirm)
    assert result["code"] == "purge_registry_full" and not archives(settings)
    assert fx.inventory(settings) == before and not (settings.ops_dir / "purge-registry").exists()


def test_no_message_sends_to_an_erasure_without_saying_so(settings, tmp_path, monkeypatch):
    seed(settings)
    cut(settings, project=TARGET)
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    with pytest.raises(PurgeRegistryError) as refused:
        engine_at(settings)
    other = fx.preview(settings, project=OTHER)
    for text in (str(refused.value), other["error"]):
        assert "is a preview" in text and "ERASE" in text and "only with --apply --confirm" in text and "another directory" in text
    assert "ERASES" in " ".join(fx.preview(settings, resume=True)["notices"])


def test_the_same_text_is_looked_for_in_linear_time():
    """Counted, not timed: every text starts with the same words, the worst case of the review (57 s for 3 000)."""
    def steps(count):
        con = sqlite3.connect(":memory:")
        for table, columns in (("item_versions", "item_id,record_json"), ("task_versions", "task_id,record_json"),
                               ("block_versions", "sequence,record_json"), ("change_events", "sequence,record_json"),
                               ("request_receipts", "sequence,record_json"), ("store_metadata", "key,value_json")):
            con.execute(f"CREATE TABLE {table}({columns})")
        text = "the same first words of every one of these messages number {} " + "word " * 30
        con.executemany("INSERT INTO item_versions VALUES(?,?)", [
            (f"{side}{n}", json.dumps({"text": text.format(n if side == "t" else n + count - 1)}))
            for side in "to" for n in range(count)])
        index = rows.TextIndex()
        found, _ = rows.same_text(con, rows.Selection(items={f"t{n}" for n in range(count)}), index)
        con.close()
        assert found == {"item:o0"}                          # the one text they share
        return index.steps
    small, large = steps(200), steps(800)
    assert large <= 4.2 * small


@pytest.mark.parametrize("text,kept,found", [
    ("Le code d'Élodie est Zébulon9", "NOTE — le CODE d'elodie, est   zebulon9 !", True),
    ("one two three four five six seven eight nine ten", "x one two three four five six seven eight nine ten y", True),
    ("one two three four five six seven eight nine ten", "x one two three four five six seven eight nine y", False),
    ("secret phrase", "secrete phrase", False), ("密码是四八二一", "他的密码是四八二一。", True), ("비밀번호 사팔이일", "내 비밀번호 사팔이일!", True)])
def test_what_same_text_finds(settings, text, kept, found):
    with engine_at(settings) as engine:
        engine.add_episode(text, project=TARGET)
        engine.add_episode(kept, project=OTHER)
    assert fx.preview(settings, project=TARGET)["same_text_elsewhere"]["total"] == int(found)


def ready_answer(settings, store_dir, *options):
    """One real server (a sub-process) on an ephemeral loopback port: (exit code, /ready, its output)."""
    if not settings.token_file.exists():
        write_secret_file(settings.token_file, b"x" * 48)
    process, port = fx.start_server(settings, store_dir, *options)
    answer, deadline = None, time.monotonic() + 60
    try:
        while ((answer is None or answer[1].get("engine_state") in ("starting", "store_ready", "retrieval_loading"))
               and process.poll() is None and time.monotonic() < deadline):
            request = urllib.request.Request(f"http://127.0.0.1:{port}/ready", headers={"Authorization": "Bearer " + "x" * 48})
            try:
                answer = (200, json.loads(urllib.request.urlopen(request, timeout=5).read()))
            except urllib.error.HTTPError as error:
                answer = (error.code, json.loads(error.read()))
            except OSError:
                time.sleep(0.05)
    finally:
        fx.ask_to_stop(process)
        output = process.communicate(timeout=30)[0].decode()
    return process.returncode, answer, output


def server_log(settings):
    return "".join(p.read_text() for p in (settings.ops_dir / "logs").glob("server.log*"))


@pytest.mark.parametrize("warm", [False, True])
def test_the_cause_of_a_refused_start_is_in_ready_and_in_the_log(settings, tmp_path, warm):
    seed(settings)
    shutil.copytree(settings.store_dir, tmp_path / "old")
    assert fx.apply(settings, project=TARGET)["ok"]
    put_back(settings, tmp_path / "old")
    code, answer, output = ready_answer(settings, settings.store_dir, *(["--warm"] if warm else []))
    log = server_log(settings)
    assert log.count("the store was not opened: purge_registry_not_applied") == 1 and "SECRETAAA" not in log + output
    assert answer[0] == 503 and answer[1]["reason"] == "purge_registry_not_applied", answer
    assert answer[1]["engine_state"] == "failed"           # with or without --warm (Codex 4.5.0 Lot 5 r1)
    assert code == 0                             # it stayed up until it was stopped: nothing to start again in a loop


@pytest.mark.parametrize("warm", [False, True])
def test_a_purge_known_for_another_place_is_said_in_ready_and_in_the_log_and_refuses_nothing(settings, tmp_path, warm):
    seed(settings)
    shutil.copytree(settings.store_dir, tmp_path / "old")
    options = ["--warm"] if warm else []
    assert "notices" not in ready_answer(settings, settings.store_dir, *options)[1][1]
    assert fx.apply(settings, project=TARGET)["ok"]
    assert "notices" not in ready_answer(settings, settings.store_dir, *options)[1][1]       # the purged store itself
    code, answer, output = ready_answer(settings, tmp_path / "old", *options)
    assert code == 0 and answer[1]["notices"] == ["purge_decided_on_another_copy"]
    # Never in the way of ``ready``: what is left is the identity of this code (a test tree), or an engine not asked for.
    assert answer[1]["reason"] in ({"ready", "build_unqualified"} if warm else {"engine_not_loaded"})
    assert server_log(settings).count("purge_decided_on_another_copy") == 1


# ---- the report against the store, whatever fails and at whatever rank ------------------------------------------------

@pytest.fixture
def three(settings, tmp_path):
    """An older copy put back under a registry of three purges: ``--resume`` has three publications to make."""
    with engine_at(settings) as engine:
        engine.add_facts([{"text": fx.MARK}], project=TARGET)
        for project, item_id in ((OTHER, "kept"), ("third", "third"), ("fourth", "fourth")):
            engine.add_episode(f"text of {item_id}", project=project, item_id=item_id)
    old = tmp_path / "old"
    shutil.copytree(settings.store_dir, old)
    for target in ({"project": TARGET}, {"item": "third"}, {"item": "fourth"}):
        assert fx.apply(settings, **target)["ok"]
    put_back(settings, old)
    return settings


def failing_at(point, rank, also=lambda: None):
    seen = []

    def fault(where):
        if where == point:
            seen.append(where)
            if len(seen) == rank:
                also()
                raise OSError(errno.EIO, "injected")
    return fault


def resume(settings, fault=lambda point: None):
    """The report of an applied ``--resume``, and the ids it had to publish, in order."""
    seen = fx.preview(settings, resume=True)
    assert seen["ok"], seen
    return (purge_mod.purge(settings, resume=True, apply=True, confirm=seen["confirm"], fault=fault),
            [p["purge_id"] for p in seen["purges"]])


def in_store(settings):
    position = purge_mod._position(settings.store_dir)
    return 0 if position is None else position["entries"]


def stopped_at(settings, report, order, rank):
    """The store holds ``rank - 1`` purges, the report says exactly those, and a last ``--resume`` publishes the others."""
    done = in_store(settings)
    assert (report["ok"], done) == (False, rank - 1), report
    if done:
        assert (report["code"], report["store_modified"]) == ("resume_incomplete", True)
        assert (report["purge_ids"], report["not_applied"]) == (order[:done], order[done:])
        assert "nothing was changed" not in report["error"]
    else:
        assert report["store_modified"] is False, report
    last, left = resume(settings)
    assert (last["ok"], last["purge_ids"], left) == (True, order[done:], order[done:])
    assert items(settings) == {"kept"}


@pytest.mark.parametrize("rank", [1, 2, 3])
def test_a_store_that_cannot_be_opened_at_any_rank_is_reported_as_it_is(three, monkeypatch, rank):
    live, opened = purge_mod._live, []

    def fails(directory):
        opened.append(directory)
        if len(opened) == rank:
            raise sqlite3.OperationalError("database is locked")
        return live(directory)
    with monkeypatch.context() as context:
        context.setattr(purge_mod, "_live", fails)
        report, order = resume(three)
    stopped_at(three, report, order, rank)


@pytest.mark.parametrize("rank", [1, 2, 3])
@pytest.mark.parametrize("point", ["after_stage_copy", "before_vacuum", "after_stage_verify", "after_registry"])
def test_a_publication_that_fails_at_any_rank_is_reported_as_it_is(three, rank, point):
    report, order = resume(three, failing_at(point, rank))
    stopped_at(three, report, order, rank)


@pytest.mark.parametrize("rank", [1, 2, 3])
@pytest.mark.parametrize("renamed", [False, True])
def test_a_store_that_cannot_be_read_after_a_failed_publication_is_reported_as_it_is(three, monkeypatch, rank, renamed):
    """The reading that judges the failure fails too: our own rename, once returned, is the proof."""
    def unreadable(directory):
        raise sqlite3.OperationalError("disk I/O error")
    with monkeypatch.context() as context:
        report, order = resume(three, failing_at("after_swap" if renamed else "after_stage_verify", rank,
                                                 lambda: context.setattr(purge_mod, "_position", unreadable)))
    if renamed:                                 # that purge is done, and the others follow
        assert (report["ok"], report["store_modified"], report["purge_ids"]) == (True, True, order)
        assert any("a closing step failed" in warning for warning in report["warnings"])
        assert items(three) == {"kept"}
    else:
        stopped_at(three, report, order, rank)


@pytest.mark.parametrize("renamed", [False, True])
def test_a_new_purge_whose_store_cannot_be_read_after_its_failure_says_the_truth(settings, monkeypatch, renamed):
    """Not renamed: the decision is withdrawn, so the server still opens the store. Renamed: the purge is done."""
    with engine_at(settings) as engine:
        engine.add_episode("to erase", project=TARGET, item_id="gone")
        engine.add_episode("to keep", project=OTHER, item_id="kept")
    monkeypatch.setenv("MEMORY_V4_OPS_DIR", str(settings.ops_dir))
    confirm = fx.preview(settings, item="gone")["confirm"]

    def unreadable(directory):
        raise sqlite3.OperationalError("disk I/O error")
    with monkeypatch.context() as context:
        report = purge_mod.purge(settings, item="gone", apply=True, confirm=confirm, fault=failing_at(
            "after_swap" if renamed else "after_registry", 1, lambda: context.setattr(purge_mod, "_position", unreadable)))
    assert (report["ok"], report["store_modified"]) == (renamed, renamed), report
    assert items(settings) == ({"kept"} if renamed else {"gone", "kept"})
    engine_at(settings).close()                 # the registry never refuses a store the report calls unchanged


def broken_after(function, error):
    """``function`` does its work, then fails: what a closing step can do once everything else is done."""
    def broken(*args, **kwargs):
        function(*args, **kwargs)
        raise error
    return broken


LAST_STEPS = {"lease": lambda context: context.setattr(purge_mod.WriterLock, "close", broken_after(
                  purge_mod.WriterLock.close, OSError(errno.EIO, "injected"))),
              "inventory": lambda context: context.setattr(purge_mod, "_partial_copies", broken_after(
                  purge_mod._partial_copies, OSError(errno.EIO, "injected"))),
              "both": lambda context: (LAST_STEPS["lease"](context), LAST_STEPS["inventory"](context))}


@pytest.mark.parametrize("step", list(LAST_STEPS))
@pytest.mark.parametrize("new", [True, False])
def test_a_purge_that_is_done_stays_done_when_a_last_step_fails(three, monkeypatch, step, new):
    """4.5.0 (Lot 5, v9), Codex round 2: the state of the publications is kept until the public answer."""
    if new:
        done, _ = resume(three)
        assert done["ok"]
    confirm = fx.preview(three, item="kept")["confirm"] if new else None
    with monkeypatch.context() as context:
        LAST_STEPS[step](context)
        report, order = ((purge_mod.purge(three, item="kept", apply=True, confirm=confirm), None) if new else
                         after_preview(three, context, step))
    assert (report["ok"], report["store_modified"]) == (True, True), report
    assert len(report["purge_ids"]) == (1 if new else 3) and report["warnings"] and "error" not in report
    assert new or report["purge_ids"] == order
    assert items(three) == (set() if new else {"kept"})


def after_preview(settings, context, step):
    """``resume``, whose preview is taken before the last steps are broken."""
    context.undo()
    seen = fx.preview(settings, resume=True)
    LAST_STEPS[step](context)
    return (purge_mod.purge(settings, resume=True, apply=True, confirm=seen["confirm"]),
            [p["purge_id"] for p in seen["purges"]])


@pytest.mark.parametrize("closing", ["lease", "connection"])
@pytest.mark.parametrize("rank", [1, 2, 3])
def test_a_partial_purge_stays_partial_when_the_closing_fails_too(three, monkeypatch, closing, rank):
    """The first failure is the one that is said; the failed closing is a warning, never « nothing was changed »."""
    seen = fx.preview(three, resume=True)
    order = [p["purge_id"] for p in seen["purges"]]

    class Closing:                              # the live connection, whose closing fails
        def __init__(self, con):
            self.con = con

        def __getattr__(self, name):
            return getattr(self.con, name)

        def close(self):
            self.con.close()
            raise sqlite3.OperationalError("disk I/O error")

    with monkeypatch.context() as context:
        fault = failing_at("after_stage_verify", rank)
        if closing == "lease":
            LAST_STEPS["lease"](context)
        else:
            live, opened = purge_mod._live, []

            def last_one_fails(directory):
                opened.append(directory)
                return Closing(live(directory)) if len(opened) == rank else live(directory)
            context.setattr(purge_mod, "_live", last_one_fails)
        report = purge_mod.purge(three, resume=True, apply=True, confirm=seen["confirm"], fault=fault)
    if closing == "lease":
        assert any("a closing step failed" in warning for warning in report["warnings"]), report
    stopped_at(three, report, order, rank)


def test_a_recorded_purge_keeps_its_command_when_the_lease_cannot_be_released(settings, monkeypatch):
    """The store is as before, but the server refuses it: ``finish_with`` must survive the failed closing."""
    with engine_at(settings) as engine:
        engine.add_episode("to erase", project=TARGET, item_id="gone")
    confirm = fx.preview(settings, item="gone")["confirm"]

    def not_withdrawn(*args):
        raise OSError(errno.EIO, "injected")
    with monkeypatch.context() as context:
        LAST_STEPS["lease"](context)
        context.setattr(registry_mod, "withdraw", not_withdrawn)
        report = purge_mod.purge(settings, item="gone", apply=True, confirm=confirm, fault=failing_at("after_registry", 1))
    assert (report["ok"], report["code"], report["store_modified"]) == (False, "purge_not_finished", False), report
    assert report["finish_with"] and items(settings) == {"gone"}
