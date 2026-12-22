"""4.5.0, Lot 5: one synthetic store where a marker sits in EVERY support, and what the purge tests read back."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import time

from memory_os_v4 import Config, MemoryItem, MemoryV4, server
from memory_os_v4 import purge_registry as registry_mod
from memory_os_v4.ops import purge as purge_mod
from memory_os_v4.ops import sqlite_backup as s4
from memory_os_v4.ops import sqlite_recovery as recovery
from memory_os_v4.ops.auth import write_secret_file
from memory_os_v4.ops.backup import load_key
from memory_os_v4.ops.settings import OpsSettings
from memory_os_v4.sqlite_migrate import migrate

# Accent, quote and backslash: the raw, the JSON and the ASCII-escaped JSON forms all differ.
MARK = 'zébule"450\\marque'
TARGET, OTHER = "cible", "autre"


def forms(text):
    found = {text.encode(), text.lower().encode()}
    for value in (text, json.dumps(text), json.dumps(text, ensure_ascii=False)):  # JSON, then JSON inside JSON
        for ascii_only in (True, False):
            found.add(json.dumps(value, ensure_ascii=ascii_only).strip('"').encode())
    return {f for f in found if f}


def holders(directory, needles):
    """Files of a directory, hidden ones and sub-directories included, whose BYTES contain one of ``needles``."""
    return sorted(str(p.relative_to(directory)) for p in Path(directory).rglob("*") if p.is_file()
                  and any(n in p.read_bytes() for n in needles))


def ops_settings(root):
    settings = OpsSettings(url="http://127.0.0.1:9/mcp/", token_file=root / "token", store_dir=root / "store",
                           backup_dir=root / "backups", backup_key=root / "key", ops_dir=root / "ops", service_label=None)
    if not settings.backup_key.exists():
        write_secret_file(settings.backup_key, b"k" * 32)
    return settings


def config(directory, *, vectors=False, **more):
    """The lexical profile (no ML package: these tests run in the bare cells too), or the hash encoder and its cache."""
    if vectors:
        return Config(data_dir=str(directory), store_backend="sqlite_s1", embed_model="hash", hash_dim=16, work_state=True,
                      **more)
    return Config.lexical(data_dir=str(directory), work_state=True, **more)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def start_server(settings, store_dir, *options, port=None):
    """One real HTTP server on ``store_dir``, on an ephemeral loopback port."""
    port = port or free_port()
    # 4.5.0 (Lot 0, classement): never an encoder inherited from the suite (P1 sets MEMORY_V4_EMBED_MODEL=hash): with the
    # lexical profile below the opening would be refused for it, and a refusal of the purge registry never be seen.
    inherited = {name: value for name, value in os.environ.items() if name != "MEMORY_V4_EMBED_MODEL"}
    env = {**inherited, "MEMORY_V4_DIR": str(store_dir), "MEMORY_V4_OPS_DIR": str(settings.ops_dir),
           "MEMORY_V4_RETRIEVAL_PROFILE": "lexical", "MEMORY_V4_STORE_BACKEND": "sqlite_s1",
           "MEMORY_V4_TOKEN_FILE": str(settings.token_file), "MEMORY_V4_URL": f"http://127.0.0.1:{port}/mcp/",
           "PYTHONDONTWRITEBYTECODE": "1"}
    return _in_its_own_group([sys.executable, "-m", "memory_os_v4", "--transport", "http", "--host", "127.0.0.1", "--port",
                              str(port), *options], env), port


def _in_its_own_group(argv, env):
    """Every server that ``ask_to_stop`` may stop. Second CI trial: Ctrl+Break sent to a process that leads no group goes to
    the whole console, and ended pytest itself (0xC000013A). The mark is checked on every system."""
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, **group)
    process.leads_a_group = True
    return process


def ask_to_stop(process):
    """The stop a user or a service manager asks for. On Windows ``terminate`` kills: there it is Ctrl+Break."""
    assert getattr(process, "leads_a_group", False), "started without _in_its_own_group: Ctrl+Break would reach the whole console"
    if process.poll() is None:
        process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)


STAND_IN = """
import json, sys
from memory_os_v4 import server
answer = json.loads(sys.argv.pop(1))
server.dispatch = lambda name, arguments: dict(answer)
server.run()
"""


def start_stand_in(settings, port, answer):
    """The real HTTP server, whose every tool call gets ``answer``."""
    return _in_its_own_group([sys.executable, "-B", "-c", STAND_IN, json.dumps(answer), "--transport", "http", "--host",
                              "127.0.0.1", "--port", str(port)], dict(os.environ))


def no_machine_guard(monkeypatch):
    class SyntheticBudget:
        def __init__(self, settings):
            pass

        def check(self):
            pass
    monkeypatch.setattr(s4, "Budget", SyntheticBudget)


def _log(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def legacy_source(directory):
    """A JSONL store (4.0.x) of two projects, the marker in each of its files."""
    directory.mkdir()
    (directory / "writer.lock").write_bytes(b"")

    def item(item_id, project, text, **more):
        return asdict(MemoryItem(id=item_id, kind="episode", text=text, project=project, created_at=100,
                                 event_time=100, **more))
    _log(directory / "items.jsonl", [item("old-target", TARGET, f"legacy {MARK}", keywords=[MARK]),
                                     item("old-other", OTHER, "legacy kept text")])
    _log(directory / "blocks.jsonl", [
        {"name": "project_state", "text": f"block {MARK}", "updated_at": 100, "scope": "project", "project": TARGET},
        {"name": "project_state", "text": "block kept", "updated_at": 100, "scope": "project", "project": OTHER}])
    def request(project, request_id, state, **more):
        return {"scope": json.dumps(["project", project]), "request_id": request_id, "state": state,
                "fingerprint": hashlib.sha256(f"{project}{request_id}{MARK}".encode()).hexdigest(),
                "operation": "memory_block_set", **more}
    _log(directory / "requests.jsonl", [
        request(TARGET, "legacy-done", "complete", result={"ok": True, "echo": MARK}),
        request(TARGET, "legacy-open", "pending"),
        request(OTHER, "legacy-done", "complete", result={"ok": True, "echo": "kept"}),
        request(OTHER, "legacy-open", "pending")])
    (directory / "meta.json").write_text(json.dumps(
        {"version": "4.0.1", "last_consolidated_by_project": {TARGET: 1.0, OTHER: 2.0}}))
    return directory


def call(name, arguments):
    result = server.local_call(name, arguments)
    assert "error" not in result and result.get("ok") is not False, result
    return result


def save_arguments(project, text, request_id):
    return {"project_label": project, "request_id": request_id, "summary": f"summary {text}",
            "messages": [{"role": "user", "content": f"message {text}", "keywords": [f"kw {text}"],
                          "facets": [{"subject": f"facet {text}", "predicate": "likes", "object": f"object {text}"}]}],
            "facts": [{"text": f"fact {text}", "entities": [f"entity {text}"], "keywords": [f"key {text}"],
                       "tags": [f"tag {text}"], "facets": [{"subject": f"s {text}", "predicate": "likes", "object": text}]}]}


def fill(project, text):
    """Every writer of the product, in one project; returns identifiers."""
    ids = {"save": call("memory_chat_save", save_arguments(project, text, "save"))}
    fact = ids["save"]["facts"]["added"][0]
    now = time.time()
    while time.time() <= now:           # a replacement is valid strictly after its target: Windows' clock moves by 15.6 ms
        time.sleep(0.001)
    correction = {"project": project, "request_id": "fix", "reason": f"reason {text}", "facts": [
        {"text": f"corrected {text}", "replaces": [fact], "entities": [text]}]}
    ids["fix"] = call("memory_add_facts", correction)
    ids["extra"] = call("memory_add_facts", {"project": project, "request_id": "extra",
                                             "facts": [{"text": f"forgotten {text}"}]})["added"][0]
    call("memory_forget", {"project": project, "item_id": ids["extra"], "reason": f"reason {text}", "request_id": "forget"})
    task = call("memory_task_create", {"project": project, "title": f"title {text}", "next_action": f"next {text}",
                                       "request_id": "task", "evidence": [{"type": "item", "ref": fact, "note": text}]})
    ids["task"] = task["task_id"]
    call("memory_task_update", {"project": project, "task_id": task["task_id"], "expected_etag": task["etag"],
                                "patch": {"status": "done", "resolution": f"resolution {text}"}, "request_id": "task2",
                                "reason": f"reason {text}"})
    call("memory_block_compare_and_set", {"project": project, "scope": "project", "name": f"block {project}",
                                          "expected_etag": None, "text": f"block text {text}",
                                          "reason": f"reason {text}", "request_id": "block"})
    engine = server._engine
    ids["doc"] = engine.add_document(f"document {text}.md", f"document body {text}", project=project)["chunk_ids"]
    engine.search(f"query {text}", project=project)
    return ids


def build(root, monkeypatch, *, vectors=False):
    """The store under test: two projects written by the real tools; with ``vectors``, over a migrated JSONL archive."""
    settings = ops_settings(root)
    if vectors:
        migrate(legacy_source(root / "jsonl"), settings.store_dir, apply=True)
    engine = MemoryV4(config=config(settings.store_dir, vectors=vectors))
    monkeypatch.setattr(server, "_engine", engine)
    try:
        ids = {OTHER: fill(OTHER, "kept"), TARGET: fill(TARGET, MARK)}
    finally:
        monkeypatch.setattr(server, "_engine", None)
        engine.close()
    return settings, ids


def preview(settings, **selection):
    return purge_mod.purge(settings, **selection)


def apply(settings, *, fault=lambda point: None, **selection):
    seen = purge_mod.purge(settings, **selection)
    assert seen["ok"], seen
    return purge_mod.purge(settings, apply=True, confirm=seen["confirm"], fault=fault, **selection)


def query(database, sql, args=()):
    con = sqlite3.connect(f"file:{database}?mode=ro&immutable=1", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def inventory(settings):
    con = s4.readonly(settings.store_dir / s4.DB, sealed=True)
    try:
        return s4.inventory(con)
    finally:
        con.close()


def project_rows(database, project):
    """Every row a project owns, table by table: the logical comparison of the acceptance criterion."""
    scopes = (project, json.dumps(["project", project]))
    key = json.dumps([project], ensure_ascii=False)[:-1] + ",%"
    return {
        "items": query(database, "SELECT * FROM items WHERE project=? ORDER BY id", (project,)),
        "item_versions": query(database, "SELECT v.* FROM item_versions v JOIN items i ON i.id=v.item_id WHERE "
                               "i.project=? ORDER BY 1,2", (project,)),
        "task_versions": query(database, "SELECT * FROM task_versions WHERE project=? ORDER BY 1,2", (project,)),
        "task_lookup": query(database, "SELECT * FROM task_lookup WHERE project=? ORDER BY 1", (project,)),
        "block_versions": query(database, "SELECT * FROM block_versions WHERE block_key LIKE ? ORDER BY 1", (key,)),
        "change_events": query(database, "SELECT * FROM change_events WHERE project=? ORDER BY 1", ("project:" + project,)),
        "request_receipts": query(database, "SELECT * FROM request_receipts WHERE scope IN (?,?) ORDER BY 1", scopes),
        "legacy_pending_requests": query(database, "SELECT * FROM legacy_pending_requests WHERE scope IN (?,?) ORDER BY 1",
                                         scopes)}


def check_project_purge(settings, *, vectors):
    """The acceptance criterion, whole: bytes of the directory, the other project row by row, the empty cache."""
    database = settings.store_dir / s4.DB
    needles = forms(MARK)
    for table, column in (("item_versions", "record_json"), ("block_versions", "record_json"), ("task_versions", "record_json"),
                          ("change_events", "record_json"), ("request_receipts", "record_json"),
                          *((("legacy_files", "contents"), ("legacy_request_log", "record_json")) if vectors else ())):
        cells = [v if isinstance(v, bytes) else v.encode() for (v,) in query(database, f"SELECT {column} FROM {table}")]
        assert any(n in cell for cell in cells for n in needles), f"the marker was never in {table}"
    blobs = [v for (v,) in query(database, "SELECT vector FROM embedding_cache")]
    prints = [json.loads(r)[k].encode() for (s, r) in query(database, "SELECT scope,record_json FROM request_receipts")
              if TARGET in s for k in ("fingerprint", "raw_args_sha256") if k in json.loads(r)]
    assert bool(blobs) is vectors and prints
    before, state = project_rows(database, OTHER), inventory(settings)
    assert all(before[name] for name in before if vectors or name != "legacy_pending_requests")

    seen = preview(settings, project=TARGET)
    assert seen["ok"] and seen["mode"] == "preview" and not seen["store_modified"] and len(seen["confirm"]) == 64
    assert MARK not in json.dumps(seen, ensure_ascii=False)
    assert inventory(settings) == state and not settings.ops_dir.exists() and not settings.backup_dir.exists()

    done = purge_mod.purge(settings, project=TARGET, apply=True, confirm=seen["confirm"])
    assert done["ok"] and done["store_modified"] and "warnings" not in done and done["backup"]["verified"]
    assert done["counts"] == seen["counts"] and all(seen["counts"][k] for k in (
        "items", "item_versions", "tasks", "task_versions", "blocks", "block_versions", "change_events_deleted",
        "receipts_blanked", "receipts_blanked_explicit",
        *(("legacy_uncertain_receipts_blanked", "embedding_cache_vectors", "legacy_files", "legacy_request_log",
           "metadata_records") if vectors else ()))), seen["counts"]

    assert holders(settings.store_dir, needles) == []
    assert holders(settings.store_dir, {v for v in blobs if any(v)}) == []
    assert holders(settings.store_dir, set(prints)) == []
    assert holders(settings.ops_dir, needles) == []                  # nor in the registry, the logs
    assert project_rows(database, OTHER) == before
    target = project_rows(database, TARGET)
    assert not any(target[t] for t in target if t not in {"request_receipts", "legacy_pending_requests"})
    after = inventory(settings)
    assert after["tables"]["embedding_cache"]["rows"] == 0 and after["schema_sha256"] == state["schema_sha256"]
    assert after["store_instance_id"] == state["store_instance_id"] and after["schema_version"] == 8
    assert sorted(p.name for p in settings.store_dir.iterdir()) == [
        *(("migration-intent.json", "migration.json") if vectors else ()), "store.sqlite3", "writer.lock"]


def check_older_archive(settings, tmp_path, *, vectors):
    """The archive made before the purge, restored: without the marker, the other project unchanged."""
    database = settings.store_dir / s4.DB
    before = project_rows(database, OTHER)
    done = apply(settings, project=TARGET)
    archive = settings.backup_dir / done["backup"]["archive"]
    engine = MemoryV4(config=config(settings.store_dir, vectors=vectors))             # the authority of a recovery is live
    try:
        engine.add_episode("written after the purge", project=OTHER, item_id="later")
        target = tmp_path / "restored"
        manifest = s4.verify_archive(archive, load_key(settings.backup_key), target)
        assert holders(target, forms(MARK))                        # the archive does hold it
        result = recovery.prepare_recovery(target / s4.DB, database, manifest,
                                           registry_dir=settings.ops_dir / "purge-registry")
        assert result["purge"]["purge_ids"] == done["purge_ids"] and result["purge"]["embedding_cache_emptied"]
        (target / "MANIFEST.json").unlink()
        assert holders(target, forms(MARK)) == []
        restored = project_rows(target / s4.DB, OTHER)
        assert restored == before
        with MemoryV4(config=config(target, vectors=vectors, write_mode="read_only")) as copy:
            assert not [i for i in copy.store.all(True) if i.project == TARGET]
            mine, theirs = (registry_mod.commitment_of(e.store._connection) for e in (copy, engine))
            assert mine["head"] == theirs["head"] and mine["epoch"] != theirs["epoch"]
        drill = s4.restore_drill(settings, archive, apply=True, reconcile=True)
        assert drill["ok"] and drill["forget_reconciliation"] == "complete", drill
        assert drill["purge"]["purge_ids"] == done["purge_ids"]
        # An archive made after the purge needs nothing from the registry but its agreement.
        saved = s4.backup(settings, apply=True)
        fresh = s4.restore_drill(settings, settings.backup_dir / saved["archive"], apply=True, reconcile=True)
        assert fresh["ok"] and "purge" not in fresh, fresh
    finally:
        engine.close()
